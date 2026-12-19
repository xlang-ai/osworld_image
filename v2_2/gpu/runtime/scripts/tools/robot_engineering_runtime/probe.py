#!/usr/bin/env python3
"""Exercise real native tools as the desktop user, without a robot solution."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path("/opt/osworld/task3-047-runtime")


def main():
    results = []
    environment = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "MUJOCO_GL": "glfw",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
    }
    with tempfile.TemporaryDirectory(prefix="robot-runtime-probe-") as name:
        work = Path(name)

        def check(label, command):
            result = subprocess.run(
                [str(p) for p in command],
                env=environment,
                cwd=work,
                capture_output=True,
                text=True,
                timeout=180,
            )
            row = {
                "name": label,
                "returncode": result.returncode,
                "stdout": result.stdout[-5000:],
                "stderr": result.stderr[-3000:],
            }
            results.append(row)
            print(json.dumps(row), flush=True)
            if result.returncode:
                raise RuntimeError("Native runtime probe failed: " + label)

        python = ROOT / "venv/bin/python"
        check(
            "engineering_reports",
            [
                python,
                "-I",
                "-B",
                "-c",
                """
import importlib.metadata as m,json
import matplotlib;matplotlib.use('Agg')
import matplotlib.pyplot as plt,pandas as pd
from reportlab.pdfgen import canvas
pd.DataFrame({'time_s':[0,1,2],'torque_Nm':[0,1,0]}).to_csv('probe.csv',index=False)
plt.plot([0,1,2],[0,1,0]);plt.savefig('probe.png');plt.close()
doc=canvas.Canvas('probe.pdf');doc.drawString(30,800,'Engineering runtime probe');doc.save()
print(json.dumps({p:m.version(p) for p in ('matplotlib','pandas','reportlab','pip')}))
""",
            ],
        )
        check(
            "python_physics_collision_render",
            [
                python,
                "-I",
                "-B",
                "-c",
                """
import importlib.metadata as m,json,platform
import numpy as np, scipy, mujoco, coacd, osqp, trimesh, jsonschema
from PIL import Image
assert platform.python_version() == '3.12.14'
versions = {p:m.version(p) for p in ('numpy','scipy','mujoco','coacd','osqp','trimesh','Pillow','jsonschema')}
box=trimesh.creation.box()
parts=coacd.run_coacd(coacd.Mesh(np.asarray(box.vertices),np.asarray(box.faces,dtype=np.int32)),seed=0)
assert len(parts)>=1
model=mujoco.MjModel.from_xml_string('<mujoco><visual><global offwidth="128" offheight="128"/></visual><worldbody><body pos="0 0 1"><freejoint/><geom type="box" size=".1 .1 .1" rgba="1 0 0 1"/></body></worldbody></mujoco>')
data=mujoco.MjData(model);mujoco.mj_step(model,data)
with mujoco.Renderer(model,height=128,width=128) as renderer:
 renderer.update_scene(data);pixels=renderer.render();assert pixels.shape==(128,128,3);assert pixels.max()>0
print(json.dumps({'python':platform.python_version(),'versions':versions,'convex_parts':len(parts),'z':float(data.qpos[2]),'render_max':int(pixels.max())}))
""",
            ],
        )
        check(
            "freecad_save_reopen_step",
            [
                ROOT / "bin/freecad-python",
                "-c",
                """
import FreeCAD as A,Part
doc=A.newDocument('NativeProbe');o=doc.addObject('Part::Feature','Box');o.Shape=Part.makeBox(2,3,4);doc.recompute();doc.saveAs('probe.FCStd');Part.export([o],'probe.step');A.closeDocument(doc.Name)
doc=A.openDocument('probe.FCStd');assert abs(doc.getObject('Box').Shape.Volume-24)<1e-9
assert abs(Part.read('probe.step').Volume-24)<1e-6
print(A.Version()[:3],doc.getObject('Box').Shape.Volume)
""",
            ],
        )
        check("kicad_version", [ROOT / "bin/kicad-cli", "version"])
        check(
            "pcb_save_reopen",
            [
                ROOT / "bin/kicad-python",
                "-c",
                """
import pcbnew as p
b=p.BOARD()
for a,z in [((10,10),(30,10)),((30,10),(30,30)),((30,30),(10,30)),((10,30),(10,10))]:
 s=p.PCB_SHAPE(b);s.SetShape(p.SHAPE_T_SEGMENT);s.SetStart(p.VECTOR2I(p.FromMM(a[0]),p.FromMM(a[1])));s.SetEnd(p.VECTOR2I(p.FromMM(z[0]),p.FromMM(z[1])));s.SetLayer(p.Edge_Cuts);s.SetWidth(p.FromMM(.05));b.Add(s)
p.SaveBoard('probe.kicad_pcb',b);b=p.LoadBoard('probe.kicad_pcb');assert len(list(b.GetDrawings()))==4;print(p.GetBuildVersion(),len(list(b.GetDrawings())))
""",
            ],
        )
        check(
            "pcb_gerbers",
            [
                ROOT / "bin/kicad-cli",
                "pcb",
                "export",
                "gerbers",
                "--output",
                str(work / "gerbers") + "/",
                "probe.kicad_pcb",
            ],
        )
        check(
            "pcb_drill",
            [
                ROOT / "bin/kicad-cli",
                "pcb",
                "export",
                "drill",
                "--output",
                str(work / "drill") + "/",
                "probe.kicad_pcb",
            ],
        )
        (work / "probe.kicad_sch").write_text(
            """(kicad_sch (version 20250114) (generator "eeschema") (uuid "07a490e1-6c7e-445b-9332-0a25ef850365") (paper "A4") (lib_symbols))"""
        )
        check(
            "schematic_netlist",
            [
                ROOT / "bin/kicad-cli",
                "sch",
                "export",
                "netlist",
                "--output",
                "probe.net",
                "probe.kicad_sch",
            ],
        )
        (work / "probe.cir").write_text(
            "* XSPICE polynomial probe\nV1 in 0 10\nR1 in 0 1000\nE1 out 0 POLY(1) in 0 0 2\nR2 out 0 1000\n.op\n.end\n"
        )
        check("ngspice_xspice", [ROOT / "bin/ngspice", "-b", "probe.cir"])
        spice = results[-1]
        if (
            "2.000000e+01" not in spice["stdout"]
            or "Error" in spice["stdout"] + spice["stderr"]
        ):
            raise RuntimeError("XSPICE operating point did not reproduce 20 V")
        check(
            "controller_user_namespace",
            [
                "/usr/bin/bwrap",
                "--unshare-user",
                "--unshare-pid",
                "--die-with-parent",
                "--ro-bind",
                "/",
                "/",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--tmpfs",
                "/tmp",
                str(python),
                "-I",
                "-B",
                "-c",
                "import numpy; print(numpy.__version__)",
            ],
        )
        check("sdk_dispatcher", [ROOT / "bin/robot-check", "--help"])
    print(json.dumps({"status": "passed", "probes": len(results)}), flush=True)


if __name__ == "__main__":
    main()
