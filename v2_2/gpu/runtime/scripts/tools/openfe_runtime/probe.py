#!/usr/bin/env python3
"""Synthetic self-check for the isolated OpenFE 1.13 GPU runtime (zero task assets)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

NAGL_MODEL_NAME = "openff-gnn-am1bcc-0.1.0-rc.3.pt"


def verify_openfe_stack() -> dict[str, object]:
    import gufe
    import kartograf
    import numpy
    import openfe
    from openfe.protocols.openmm_rfe import RelativeHybridTopologyProtocol
    from openfe.setup import KartografAtomMapper
    import openff.nagl
    import openff.toolkit
    from openff.toolkit import Molecule as OFFMolecule
    from openff.units import unit as off_unit
    import openmm
    import openmm.app as app
    import openmm.unit as unit
    import openmmforcefields
    from openmmforcefields.generators import SystemGenerator
    import openmmtools
    import posebusters
    import rdkit
    from rdkit import Chem
    from rdkit.Chem import AllChem
    import scipy
    import spyrmsd
    from spyrmsd import molecule, rmsd

    platforms = [
        openmm.Platform.getPlatform(i).getName()
        for i in range(openmm.Platform.getNumPlatforms())
    ]
    if "CUDA" not in platforms:
        raise RuntimeError(f"CUDA platform unavailable in OpenMM: {platforms}")

    mps_bin = shutil.which("nvidia-cuda-mps-control")
    if not mps_bin:
        raise RuntimeError("nvidia-cuda-mps-control not found on PATH")

    # 1. Synthetic 3D-aligned ethanol -> methanol pair for offline NAGL, Kartograf,
    #    OpenFE RelativeHybridTopologyProtocol DAG creation, CUDA PME MD, PoseBusters, and spyrmsd.
    mol_a = Chem.AddHs(Chem.MolFromSmiles("CCO"))
    AllChem.EmbedMolecule(mol_a, AllChem.ETKDGv3())
    AllChem.MMFFOptimizeMolecule(mol_a)

    # Align methanol onto ethanol's C-O bond so Kartograf 3D overlap is deterministic.
    mol_b = Chem.AddHs(Chem.MolFromSmiles("CO"))
    AllChem.EmbedMolecule(mol_b, AllChem.ETKDGv3())
    AllChem.MMFFOptimizeMolecule(mol_b)
    from rdkit.Chem import rdMolAlign

    co_patt = Chem.MolFromSmarts("[CH2,CH3]-[OH1]")
    match_a = mol_a.GetSubstructMatch(co_patt)
    match_b = mol_b.GetSubstructMatch(co_patt)
    # Include the hydroxyl H (3 atoms) for exact rigid 3D alignment
    oh_a = [
        n.GetIdx()
        for n in mol_a.GetAtomWithIdx(match_a[1]).GetNeighbors()
        if n.GetAtomicNum() == 1
    ][0]
    oh_b = [
        n.GetIdx()
        for n in mol_b.GetAtomWithIdx(match_b[1]).GetNeighbors()
        if n.GetAtomicNum() == 1
    ][0]
    rdMolAlign.AlignMol(
        mol_b,
        mol_a,
        atomMap=[(match_b[0], match_a[0]), (match_b[1], match_a[1]), (oh_b, oh_a)],
    )

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        sdf_a = td_path / "ethanol.sdf"
        sdf_b = td_path / "methanol.sdf"
        for m, p in ((mol_a, sdf_a), (mol_b, sdf_b)):
            w = Chem.SDWriter(str(p))
            w.write(m)
            w.close()

        # Verify offline NAGL AM1-BCC charge assignment + OpenMM CUDA explicit-solvent PME step
        off_a = OFFMolecule.from_file(str(sdf_a))
        off_a.assign_partial_charges(partial_charge_method=NAGL_MODEL_NAME)
        if (
            off_a.partial_charges is None
            or len(off_a.partial_charges) != mol_a.GetNumAtoms()
        ):
            raise RuntimeError(
                "NAGL partial charge assignment failed on synthetic ethanol"
            )

        modeller = app.Modeller(
            off_a.to_topology().to_openmm(), off_a.conformers[0].to_openmm()
        )
        sg = SystemGenerator(
            forcefields=["amber/ff14SB.xml", "amber/tip3p_standard.xml"],
            small_molecule_forcefield="openff-2.2.1",
            molecules=[off_a],
            periodic_forcefield_kwargs={
                "nonbondedMethod": app.PME,
                "nonbondedCutoff": 0.9 * unit.nanometer,
                "constraints": app.HBonds,
            },
        )
        modeller.addSolvent(
            sg.forcefield,
            model="tip3p",
            padding=1.0 * unit.nanometer,
            ionicStrength=0.15 * unit.molar,
        )
        system = sg.create_system(modeller.topology)
        integrator = openmm.LangevinMiddleIntegrator(
            298.15 * unit.kelvin, 1.0 / unit.picosecond, 0.002 * unit.picosecond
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
        sim.step(100)
        del sim, integrator, system

        # Verify Kartograf atom mapping + OpenFE RelativeHybridTopologyProtocol DAG setup
        comp_a = openfe.SmallMoleculeComponent.from_sdf_file(str(sdf_a))
        comp_b = openfe.SmallMoleculeComponent.from_sdf_file(str(sdf_b))
        mapper = KartografAtomMapper(atom_map_hydrogens=True, atom_max_distance=1.5)
        mapping = next(mapper.suggest_mappings(comp_a, comp_b), None)
        if mapping is None or len(mapping.componentA_to_componentB) < 2:
            raise RuntimeError(
                "KartografAtomMapper failed on synthetic ethanol->methanol"
            )

        settings = RelativeHybridTopologyProtocol.default_settings()
        settings.protocol_repeats = 1
        settings.simulation_settings.n_replicas = 5
        settings.lambda_settings.lambda_windows = 5
        settings.simulation_settings.equilibration_length = 0.01 * off_unit.nanosecond
        settings.simulation_settings.production_length = 0.01 * off_unit.nanosecond
        settings.partial_charge_settings.partial_charge_method = "nagl"
        settings.partial_charge_settings.nagl_model = NAGL_MODEL_NAME
        settings.engine_settings.compute_platform = "cuda"
        proto = RelativeHybridTopologyProtocol(settings=settings)
        solvent = openfe.SolventComponent()
        dag = proto.create(
            stateA=openfe.ChemicalSystem({"ligand": comp_a, "solvent": solvent}),
            stateB=openfe.ChemicalSystem({"ligand": comp_b, "solvent": solvent}),
            mapping=mapping,
        )
        if not list(dag.protocol_units):
            raise RuntimeError("OpenFE protocol DAG produced zero units")

        # Verify PoseBusters + spyrmsd
        pb = posebusters.PoseBusters(config="mol")
        pb_df = pb.bust([str(sdf_a)], None, None)
        if not bool(pb_df["all_atoms_connected"].iloc[0]):
            raise RuntimeError("PoseBusters check failed on synthetic ethanol")

        rmol = molecule.Molecule.from_rdkit(mol_a)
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
        "openfe": openfe.__version__,
        "gufe": gufe.__version__,
        "kartograf": kartograf.__version__,
        "openmm": openmm.__version__,
        "openmm_platforms": platforms,
        "openmmtools": openmmtools.__version__,
        "openmmforcefields": openmmforcefields.__version__,
        "openff_toolkit": openff.toolkit.__version__,
        "openff_nagl": openff.nagl.__version__,
        "nagl_model": NAGL_MODEL_NAME,
        "rdkit": rdkit.__version__,
        "posebusters": posebusters.__version__,
        "spyrmsd": spyrmsd.__version__,
        "numpy": numpy.__version__,
        "scipy": scipy.__version__,
        "mps_control": mps_bin,
    }


if __name__ == "__main__":
    out_file = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    result = {"scientific": verify_openfe_stack()}
    rendered = json.dumps(result, indent=2, sort_keys=True)
    if out_file is not None:
        out_file.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
