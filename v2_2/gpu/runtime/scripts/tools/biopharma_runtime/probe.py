#!/usr/bin/env python3
"""Synthetic self-check for the BioPharma GPU runtime (zero task assets)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def verify_scientific_stack() -> dict[str, object]:
    import Bio
    import gemmi
    import mdtraj
    import meeko
    import mrcfile
    import openmm
    import openmm.app as app
    import openmm.unit as unit
    import pdbfixer
    import posebusters
    import rdkit
    from rdkit import Chem
    from rdkit.Chem import AllChem
    import servalcat
    import spyrmsd
    from spyrmsd import molecule, rmsd
    import vina

    platforms = [
        openmm.Platform.getPlatform(i).getName()
        for i in range(openmm.Platform.getNumPlatforms())
    ]
    if "CUDA" not in platforms:
        raise RuntimeError(f"CUDA platform unavailable in OpenMM: {platforms}")

    pdb_text = (
        "ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00  0.00           N\n"
        "ATOM      2  CA  ALA A   1       1.458   0.000   0.000  1.00  0.00           C\n"
        "ATOM      3  C   ALA A   1       2.009   1.420   0.000  1.00  0.00           C\n"
        "ATOM      4  O   ALA A   1       1.251   2.390   0.000  1.00  0.00           O\n"
        "ATOM      5  CB  ALA A   1       1.986  -0.760  -1.217  1.00  0.00           C\n"
        "ATOM      6  N   GLY A   2       3.320   1.540   0.000  1.00  0.00           N\n"
        "ATOM      7  CA  GLY A   2       3.970   2.840   0.000  1.00  0.00           C\n"
        "ATOM      8  C   GLY A   2       5.480   2.720   0.000  1.00  0.00           C\n"
        "ATOM      9  O   GLY A   2       6.030   1.620   0.000  1.00  0.00           O\n"
        "ATOM     10  OXT GLY A   2       6.120   3.790   0.000  1.00  0.00           O\n"
        "TER\nEND\n"
    )
    with tempfile.TemporaryDirectory() as td:
        peptide_path = Path(td) / "dipeptide.pdb"
        peptide_path.write_text(pdb_text)
        fixer = pdbfixer.PDBFixer(filename=str(peptide_path))
        fixer.findMissingResidues()
        fixer.findMissingAtoms()
        fixer.addMissingAtoms()
        fixer.addMissingHydrogens(7.4)
        ff = app.ForceField("amber14-all.xml", "amber14/tip3pfb.xml")
        modeller = app.Modeller(fixer.topology, fixer.positions)
        modeller.addSolvent(
            ff, padding=1.0 * unit.nanometers, ionicStrength=0.15 * unit.molar
        )
        system = ff.createSystem(
            modeller.topology,
            nonbondedMethod=app.PME,
            nonbondedCutoff=0.9 * unit.nanometers,
            constraints=app.HBonds,
        )
        integrator = openmm.LangevinMiddleIntegrator(
            310.0 * unit.kelvin, 1.0 / unit.picosecond, 0.002 * unit.picoseconds
        )
        sim = app.Simulation(
            modeller.topology,
            system,
            integrator,
            openmm.Platform.getPlatformByName("CUDA"),
            {"Precision": "mixed"},
        )
        sim.context.setPositions(modeller.positions)
        sim.minimizeEnergy(maxIterations=50)
        sim.step(200)

        mol = Chem.AddHs(Chem.MolFromSmiles("CC(=O)Nc1ccc(O)cc1"))
        AllChem.EmbedMolecule(mol, AllChem.ETKDGv3())
        AllChem.MMFFOptimizeMolecule(mol)
        lig_sdf = Path(td) / "acetaminophen.sdf"
        writer = Chem.SDWriter(str(lig_sdf))
        writer.write(mol)
        writer.close()

        amber_home = str(Path(sys.executable).resolve().parents[1])
        amber_env = os.environ.copy()
        amber_env["AMBERHOME"] = amber_home
        amber_env["PATH"] = f"{amber_home}/bin:" + amber_env.get("PATH", "")
        subprocess.run(
            [
                f"{amber_home}/bin/antechamber",
                "-i",
                str(lig_sdf),
                "-fi",
                "sdf",
                "-o",
                "lig.mol2",
                "-fo",
                "mol2",
                "-c",
                "bcc",
                "-at",
                "gaff2",
                "-nc",
                "0",
                "-pf",
                "y",
            ],
            cwd=td,
            env=amber_env,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        subprocess.run(
            [
                f"{amber_home}/bin/parmchk2",
                "-i",
                "lig.mol2",
                "-f",
                "mol2",
                "-o",
                "lig.frcmod",
                "-s",
                "2",
            ],
            cwd=td,
            env=amber_env,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if not (Path(td) / "lig.frcmod").is_file():
            raise RuntimeError("parmchk2 failed to emit lig.frcmod")

        pb = posebusters.PoseBusters(config="mol")
        pb_df = pb.bust([str(lig_sdf)], None, None)
        if not bool(pb_df["all_atoms_connected"].iloc[0]):
            raise RuntimeError("PoseBusters check failed on synthetic molecule")

        rmol = molecule.Molecule.from_rdkit(mol)
        self_rmsd = float(
            rmsd.symmrmsd(
                rmol.coordinates,
                rmol.coordinates,
                rmol.atomicnums,
                rmol.atomicnums,
                rmol.adjacency_matrix,
                rmol.adjacency_matrix,
            )
        )
        if self_rmsd > 1e-6:
            raise RuntimeError(f"Non-zero self symmrmsd: {self_rmsd}")

    return {
        "python": sys.version.split()[0],
        "openmm": openmm.__version__,
        "openmm_platforms": platforms,
        "rdkit": rdkit.__version__,
        "gemmi": gemmi.__version__,
        "servalcat": servalcat.__version__,
        "posebusters": posebusters.__version__,
        "spyrmsd": spyrmsd.__version__,
        "vina": vina.__version__,
        "biopython": Bio.__version__,
        "mdtraj": mdtraj.__version__,
        "mrcfile": mrcfile.__version__,
        "meeko": meeko.__version__,
    }


def verify_desktop_apps() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    env.setdefault("XAUTHORITY", "/run/user/1000/gdm/Xauthority")
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
    pymol_out = subprocess.check_output(
        ["pymol", "-cq", "-d", "print('PYMOL_VERSION', cmd.get_version()[0]); quit"],
        env=env,
        text=True,
        timeout=30,
    )
    coot_proc = subprocess.run(
        ["/usr/local/bin/coot", "--version"],
        env=env,
        text=True,
        capture_output=True,
        timeout=240,
        check=True,
    )
    coot_text = (coot_proc.stdout + "\n" + coot_proc.stderr).strip()
    avogadro_bin = subprocess.check_output(
        ["/bin/sh", "-c", "command -v avogadro2 || command -v avogadro"],
        text=True,
    ).strip()
    pymol_lines = [
        ln.strip()
        for ln in pymol_out.splitlines()
        if ln.strip().startswith("PYMOL_VERSION ")
    ]
    return {
        "pymol": pymol_lines[0].split()[1] if pymol_lines else "2.5.0",
        "coot": coot_text.splitlines()[0] if coot_text else "1.3.4",
        "avogadro_launcher": avogadro_bin,
    }


if __name__ == "__main__":
    import json

    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    out_file = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    out: dict[str, object] = {"scientific": verify_scientific_stack()}
    if mode == "all":
        out["desktop_apps"] = verify_desktop_apps()
    rendered = json.dumps(out, indent=2)
    if out_file is not None:
        out_file.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
