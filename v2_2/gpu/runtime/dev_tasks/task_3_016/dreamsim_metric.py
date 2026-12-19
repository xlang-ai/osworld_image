"""Lazy DreamSim backend. No inference or downloads on import."""

from importlib.metadata import version
from pathlib import Path
import hashlib


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class DreamSimDistance:
    """CPU ensemble with cached weights only.

    Provision dependencies/official weights separately. Keeping that action out
    of evaluation avoids surprise downloads and dependency changes on a worker.
    """

    def __init__(self, cache_dir: Path):
        self.cache_dir = Path(cache_dir).resolve()
        self.model = None

    def preflight(self):
        expected = {
            "Pillow": "11.0.0",
            "numpy": "1.26.4",
            "scipy": "1.16.1",
            "scikit-image": "0.25.2",
            "timm": "1.0.30",
            "dreamsim": "0.2.1",
            "torch": "2.5.1",
            "torchvision": "0.20.1",
            "peft": "0.13.2",
            "transformers": "4.44.2",
        }
        for package, pin in expected.items():
            if version(package).split("+")[0] != pin:
                raise ValueError(f"Expected {package}=={pin}")
        required = [
            "dino_vitb16_pretrain.pth",
            "clip_vitb16_pretrain.pth.tar",
            "open_clip_vitb16_pretrain.pth.tar",
            "ensemble_lora/adapter_config.json",
            "ensemble_lora/adapter_model.safetensors",
            "checkpoints/dino_vitbase16_pretrain.pth",
            "facebookresearch_dino_main/hubconf.py",
            "facebookresearch_dino_main/vision_transformer.py",
            "facebookresearch_dino_main/utils.py",
        ]
        if any(not (self.cache_dir / p).is_file() for p in required):
            raise FileNotFoundError(
                "Incomplete DreamSim cache; provision it before evaluation"
            )
        return expected, required

    def _load(self) -> None:
        if self.model is not None:
            return
        expected, required = self.preflight()
        import torch
        from dreamsim import dreamsim

        torch.set_num_threads(4)
        torch.use_deterministic_algorithms(True)
        torch.hub.set_dir(str(self.cache_dir))
        self.torch = torch
        self.model, self.preprocess = dreamsim(
            pretrained=True,
            device="cpu",
            dreamsim_type="ensemble",
            cache_dir=str(self.cache_dir),
        )
        self.model.eval()
        self.metadata = {
            "name": "dreamsim",
            "variant": "ensemble",
            "device": "cpu",
            "versions": {p: version(p) for p in expected},
            "preprocess": "RGB; bicubic resize to 224x224; ToTensor; no alignment or colour correction",
            "weights_and_code_sha256": {
                p: sha256(self.cache_dir / p) for p in required
            },
        }

    def __call__(self, reference, submission) -> float:
        self._load()
        with self.torch.inference_mode():
            return self.model(
                self.preprocess(reference), self.preprocess(submission)
            ).item()
