"""
monkeyocr_runner.py: run MonkeyOCR's parse.py with one portability fix, without editing the MonkeyOCR clone.

MonkeyOCR's `transformers` backend hard-codes attn_implementation="flash_attention_2" whenever the device is
CUDA (magic_pdf/model/custom_model.py). flash-attn has no Windows wheels and is often missing elsewhere, so the
model fails to load. When flash-attn is not installed, this swaps in PyTorch's built-in "sdpa" attention.
Where flash-attn is installed, nothing changes.

The fix lives here rather than in the clone because phase1_ocr.py can clone MonkeyOCR fresh on a new machine,
which would throw away an edit to MonkeyOCR's own files.

Usage, from inside the MonkeyOCR folder (phase1_ocr.py does this):
    python /path/to/monkeyocr_runner.py <the same arguments as parse.py>
"""
from __future__ import annotations

import importlib.util
import os
import runpy
import sys


def _fall_back_from_flash_attention() -> None:
    if importlib.util.find_spec("flash_attn") is not None:
        return
    from transformers import modeling_utils

    original = modeling_utils.PreTrainedModel.from_pretrained.__func__

    def from_pretrained(cls, *args, **kwargs):
        if kwargs.get("attn_implementation") == "flash_attention_2":
            kwargs["attn_implementation"] = "sdpa"
        return original(cls, *args, **kwargs)

    modeling_utils.PreTrainedModel.from_pretrained = classmethod(from_pretrained)


def main() -> None:
    repo = os.getcwd()
    if not os.path.isfile(os.path.join(repo, "parse.py")):
        sys.exit(f"monkeyocr_runner: run this from the MonkeyOCR folder (no parse.py in {repo})")
    sys.path.insert(0, repo)                       # parse.py imports magic_pdf from the MonkeyOCR folder
    _fall_back_from_flash_attention()
    sys.argv = ["parse.py", *sys.argv[1:]]
    runpy.run_path(os.path.join(repo, "parse.py"), run_name="__main__")


if __name__ == "__main__":
    main()
