set -eu
export DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority
export HOME=$(mktemp -d /tmp/slicer-test.XXXXXX)
trap 'rm -rf "$HOME"' EXIT
cd "$HOME"
cat >test.py <<'PY'
import numpy as np,os,slicer,traceback
try:
 v=slicer.app.applicationVersion
 print("SLICER_VERSION",v,flush=True)
 assert v=='5.6.2',v
 a=np.arange(120,dtype=np.int16).reshape(4,5,6)
 n=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode")
 slicer.util.updateVolumeFromArray(n,a)
 n.SetSpacing(0.75,0.8,2.0)
 path=os.path.join(os.environ['HOME'],'test.nii.gz')
 assert slicer.util.saveNode(n,path)
 m=slicer.util.loadVolume(path)
 assert np.array_equal(slicer.util.arrayFromVolume(m),a)
 assert np.allclose(m.GetSpacing(), n.GetSpacing())
 w=slicer.util.mainWindow()
 slicer.app.processEvents()
 print("SLICER_NIFTI_OK",m.GetSpacing(),w.isVisible(),flush=True)
 assert w.isVisible()
 open(os.path.join(os.environ['HOME'],'ok'),'w').write(v)
except Exception:
 traceback.print_exc()
slicer.util.exit()
PY
timeout -k 4 100 /opt/Slicer/Slicer --no-splash --no-settings --python-script "$HOME/test.py" >out 2>&1 || { tail -20 out; exit 1; }
grep -E "SLICER_VERSION|SLICER_NIFTI_OK" out
test -f ok
