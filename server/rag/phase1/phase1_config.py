"""
phase1_config.py — one place for every Phase 1 setting, driven by a .env file.

Precedence (highest first):
    1. command-line flags            (--root, --limit, --table-mode, ...)
    2. real environment variables    (export / set / Colab os.environ)
    3. the .env file
    4. built-in defaults

Relative paths in the .env are resolved like this:
    PHASE1_ROOT          -> relative to the folder that contains the .env file
    every other *_DIR /
    *_PATH / *_CHECKPOINT -> relative to PHASE1_ROOT

.env lookup order: --env-file, $PHASE1_ENV_FILE, ./.env (current folder), <this script's folder>/.env
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent


MONKEYOCR_BACKENDS = {"auto", "default", "lmdeploy", "vllm", "transformers", "api",
                      "lmdeploy_queue", "vllm_queue", "vllm_async"}


class SetupError(RuntimeError):
    """A problem the user can fix (missing file, bad setting). Printed without a traceback."""


def setup_console() -> None:
    """Windows consoles default to cp1252 and crash on emoji / non-ASCII log lines."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


# ------------------------------------------------------------------ .env parsing

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def parse_env_file(path: Path) -> dict[str, str]:
    """Minimal, dependency-free .env parser (KEY=VALUE, # comments, optional quotes)."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        m = _LINE.match(raw)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        if val[:1] in ("'", '"') and val.rfind(val[0]) > 0:
            val = val[1:val.rfind(val[0])]          # quoted: keep everything inside, incl. '#'
        elif val.startswith("#"):
            val = ""                                              # "KEY=   # comment" -> empty value
        else:
            val = re.split(r"\s+#", val, maxsplit=1)[0].strip()   # unquoted: strip inline comment
        values[key] = val
    return values


def find_env_file(explicit: str | os.PathLike | None = None) -> Path | None:
    candidates = [explicit, os.environ.get("PHASE1_ENV_FILE"), Path.cwd() / ".env", HERE / ".env"]
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c).resolve()
    if explicit:
        raise SetupError(f"--env-file not found: {explicit}")
    return None


# ------------------------------------------------------------------ typed settings

def _bool(v: str | None, default: bool) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "y", "on")


def _int_or_none(v: str | None, name: str) -> int | None:
    if v is None or v.strip() == "" or v.strip().lower() in ("none", "null", "0"):
        return None
    try:
        return int(v)
    except ValueError:
        raise SetupError(f"{name} must be an integer, got {v!r}")


def _num(v: str | None, default, cast, name: str):
    if v is None or v.strip() == "":
        return default
    try:
        return cast(v)
    except ValueError:
        raise SetupError(f"{name} must be a {cast.__name__}, got {v!r}")


def _opt_str(v: str | None) -> str | None:
    return v.strip() if v and v.strip() and v.strip().lower() not in ("none", "null") else None


def _resolve(value: str, base: Path) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(value)))
    return p if p.is_absolute() else (base / p).resolve()


@dataclass
class Settings:
    env_file: Path | None
    # ---- layout
    root: Path
    data_dir: Path
    csv_path: Path
    output_dir: Path
    checkpoint_dir: Path
    ocr_checkpoint: Path
    extraction_dir: Path
    extraction_checkpoint: Path
    scripts_dir: Path
    # ---- MonkeyOCR
    monkeyocr_path: Path
    monkeyocr_repo_url: str
    monkeyocr_model: str
    monkeyocr_auto_clone: bool
    monkeyocr_local_copy: Path | None
    monkeyocr_python: str
    monkeyocr_backend: str              # "" = keep MonkeyOCR's own model_configs.yaml
    ocr_page_timeout: int | None
    # ---- OCR options
    dpi: int
    limit: int | None
    doc_group_filter: str | None
    classification_filter: str | None
    # ---- parsing options
    table_parse_mode: str
    llm_model_name: str
    llm_cache_path: Path
    llm_max_new_tokens: int
    toc_nav_threshold: float
    toc_check_first_n: int
    parse_max_pages: int | None
    # set by phase1_ocr.prepare_monkeyocr(): the config file passed to parse.py with -c, if any
    monkeyocr_config_file: Path | None = None

    def describe(self, title: str) -> None:
        print(f"\n{title}")
        print(f"  .env file      : {self.env_file or '(none found - using defaults)'}")
        print(f"  Root           : {self.root}")
        print(f"  CSV            : {self.csv_path}")
        print(f"  Data dir       : {self.data_dir}")
        print(f"  OCR output     : {self.output_dir}")
        print(f"  Extraction out : {self.extraction_dir}")
        print(f"  OCR checkpoint : {self.ocr_checkpoint}")
        print(f"  Extract chkpt  : {self.extraction_checkpoint}")
        print(f"  Filters        : group={self.doc_group_filter} classification={self.classification_filter} limit={self.limit}")
        print(f"  MonkeyOCR      : backend={self.monkeyocr_backend or 'as in model_configs.yaml'}")


def load_settings(env_file: str | os.PathLike | None = None, overrides: dict | None = None) -> Settings:
    """Build Settings. `overrides` maps ENV_VAR_NAME -> value; None values are ignored."""
    env_path = find_env_file(env_file)
    file_vals = parse_env_file(env_path) if env_path else {}
    base_for_root = env_path.parent if env_path else Path.cwd()
    over = {k: str(v) for k, v in (overrides or {}).items() if v is not None}
    v = {**file_vals, **os.environ, **over}          # overrides > real env > .env file

    def g(name: str, default: str | None = None) -> str | None:
        return v.get(name, default)

    root = _resolve(g("PHASE1_ROOT", ".") or ".", base_for_root)

    def p(name: str, default: str) -> Path:
        return _resolve(g(name) or default, root)

    checkpoint_dir = p("CHECKPOINT_DIR", "checkpoint")
    data_dir = p("DATA_DIR", "data")

    mode = (g("TABLE_PARSE_MODE", "text") or "text").strip().lower()
    if mode not in ("text", "llm"):
        raise SetupError(f"TABLE_PARSE_MODE must be 'text' or 'llm', got {mode!r}")

    local_copy = _opt_str(g("MONKEYOCR_LOCAL_COPY"))

    # MonkeyOCR's default backend, lmdeploy, needs Triton, which does not run on Windows. "auto" therefore
    # uses the transformers backend on Windows and leaves MonkeyOCR's own choice everywhere else.
    backend = (_opt_str(g("MONKEYOCR_BACKEND")) or "auto").lower()
    if backend not in MONKEYOCR_BACKENDS:
        raise SetupError(f"MONKEYOCR_BACKEND must be one of {', '.join(sorted(MONKEYOCR_BACKENDS))}, got {backend!r}")
    if backend == "auto":
        backend = "transformers" if sys.platform == "win32" else ""
    elif backend == "default":
        backend = ""

    return Settings(
        env_file=env_path,
        root=root,
        data_dir=data_dir,
        csv_path=_resolve(g("CSV_PATH") or str(data_dir / "data_information.csv"), root),
        output_dir=p("OUTPUT_DIR", "output"),
        checkpoint_dir=checkpoint_dir,
        ocr_checkpoint=_resolve(g("OCR_CHECKPOINT") or str(checkpoint_dir / "ocr_checkpoint.json"), root),
        extraction_dir=p("EXTRACTION_DIR", "content_extraction"),
        extraction_checkpoint=_resolve(
            g("EXTRACTION_CHECKPOINT") or str(checkpoint_dir / "content_extraction_checkpoint.json"), root),
        scripts_dir=p("SCRIPTS_DIR", "scripts"),
        monkeyocr_path=p("MONKEYOCR_PATH", "MonkeyOCR"),
        monkeyocr_repo_url=g("MONKEYOCR_REPO_URL", "https://github.com/Yuliang-Liu/MonkeyOCR.git"),
        monkeyocr_model=g("MONKEYOCR_MODEL", "MonkeyOCR-pro-3B"),
        monkeyocr_auto_clone=_bool(g("MONKEYOCR_AUTO_CLONE"), True),
        monkeyocr_local_copy=_resolve(local_copy, root) if local_copy else None,
        monkeyocr_python=_opt_str(g("MONKEYOCR_PYTHON")) or sys.executable,
        monkeyocr_backend=backend,
        ocr_page_timeout=_int_or_none(g("OCR_PAGE_TIMEOUT"), "OCR_PAGE_TIMEOUT"),
        dpi=_num(g("OCR_DPI"), 300, int, "OCR_DPI"),
        limit=_int_or_none(g("OCR_LIMIT"), "OCR_LIMIT"),
        doc_group_filter=_opt_str(g("DOC_GROUP_FILTER")),
        classification_filter=_opt_str(g("CLASSIFICATION_FILTER")),
        table_parse_mode=mode,
        llm_model_name=g("LLM_MODEL_NAME", "Qwen/Qwen3.5-4B"),
        llm_cache_path=p("LLM_CACHE_PATH", "model_cache"),
        llm_max_new_tokens=_num(g("LLM_MAX_NEW_TOKENS"), 512, int, "LLM_MAX_NEW_TOKENS"),
        toc_nav_threshold=_num(g("TOC_NAV_THRESHOLD"), 0.80, float, "TOC_NAV_THRESHOLD"),
        toc_check_first_n=_num(g("TOC_CHECK_FIRST_N"), 6, int, "TOC_CHECK_FIRST_N"),
        parse_max_pages=_int_or_none(g("PARSE_MAX_PAGES"), "PARSE_MAX_PAGES"),
    )


# ------------------------------------------------------------------ shared helper

def print_checkpoint_status(path: Path, title: str) -> None:
    """Replacement for the notebooks' 'Checkpoint inspection' cells."""
    if not path.exists():
        print(f"No checkpoint found yet: {path}")
        return
    cp = json.loads(path.read_text(encoding="utf-8"))
    print(f"{title}\n  Last updated : {cp.get('last_updated')}\n  Total files  : {len(cp['files'])}\n")
    for key, entry in cp["files"].items():
        group, classification, stem = key.split("|", 2)
        n_done = len(entry.get("completed_pages", {}))
        n_failed = len(entry.get("failed_pages", {}))
        status = entry.get("status", "unknown")
        icon = "OK  " if status == "completed" else ("FAIL" if n_failed else "... ")
        extra = f" | mode={entry['table_parse_mode']}" if "table_parse_mode" in entry else ""
        print(f"  [{icon}] [{classification}] {group} / {stem}")
        print(f"         pages: {n_done}/{entry.get('total_pages', '?')} done, {n_failed} failed | status: {status}{extra}")
        for pg, info in entry.get("failed_pages", {}).items():
            print(f"         page {pg}: {str(info.get('error', ''))[:100]}")