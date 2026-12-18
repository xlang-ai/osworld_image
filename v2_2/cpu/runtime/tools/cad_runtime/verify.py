"""Exercise the CAD evaluator runtime independently of benchmark task assets."""

import importlib.metadata as metadata
import json
from pathlib import Path
import tempfile

import numpy as np
from numba import njit
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer


@njit
def squares(values):
    return (values * values).sum()


def volume(shape) -> float:
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return properties.Mass()


def main() -> None:
    shape = BRepAlgoAPI_Cut(
        BRepPrimAPI_MakeBox(3.0, 3.0, 3.0).Shape(),
        BRepPrimAPI_MakeBox(1.0, 1.0, 1.0).Shape(),
    ).Shape()
    assert BRepCheck_Analyzer(shape).IsValid()
    measured = volume(shape)
    assert abs(measured - 26.0) < 1e-9
    with tempfile.TemporaryDirectory(prefix="cad-smoke-") as root:
        path = str(Path(root) / "difference.step")
        writer = STEPControl_Writer()
        assert writer.Transfer(shape, STEPControl_AsIs) == IFSelect_RetDone
        assert writer.Write(path) == IFSelect_RetDone
        reader = STEPControl_Reader()
        assert reader.ReadFile(path) == IFSelect_RetDone
        assert reader.TransferRoots() > 0
        restored = reader.OneShape()
        assert BRepCheck_Analyzer(restored).IsValid()
        reopened_volume = volume(restored)
        assert abs(reopened_volume - measured) < 1e-9
    result = float(squares(np.array([1.0, 2.0, 3.0])))
    assert result == 14.0
    expected = dict(
        line.split("==")
        for line in Path(__file__)
        .with_name("requirements.txt")
        .read_text()
        .splitlines()
        if line.strip()
    )
    versions = {name: metadata.version(name) for name in expected}
    assert versions == expected
    print(
        json.dumps(
            {
                "versions": versions,
                "boolean_difference_mm3": measured,
                "step_reopened_volume_mm3": reopened_volume,
                "numba_result": result,
            }
        )
    )


if __name__ == "__main__":
    main()
