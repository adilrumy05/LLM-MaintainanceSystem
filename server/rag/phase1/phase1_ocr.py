#!/usr/bin/env python3
"""
phase1_ocr.py — Phase 1 OCR (script version of phase1_ocr.ipynb).

Reads data_information.csv, rasterises each PDF page-by-page at OCR_DPI, runs MonkeyOCR on every
page and writes output/{classification}/{document_group_id}/{filename_stem}/page_{N}/.
Progress is checkpointed after every page, so re-running skips finished pages.

All settings come from .env (see .env.example and phase1_config.py).

    python phase1_ocr.py                       # process everything in the manifest
    python phase1_ocr.py --limit 1             # only the first document group
    python phase1_ocr.py --doc-group panasonic_aircon_CS-PW24KE --classification MANUAL
    python phase1_ocr.py --status              # show checkpoint progress and exit
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from phase1_config import SetupError, Settings, load_settings, print_checkpoint_status, setup_console

OPTIONAL_COLS = ["category_level_1", "category_level_2", "model_number", "date_added", "notes"]
REQUIRED_COLS = {"document_group_id", "filename", "classification"}


# ============================================================ checkpoint

class OcrCheckpoint:
    """Same JSON layout as the notebook: {"last_updated": ..., "files": {"group|CLASS|stem": {...}}}."""

    def __init__(self, path: Path):
        self.path = path
        self.data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                pages = sum(len(v.get("completed_pages", {})) for v in data.get("files", {}).values())
                print(f"Loaded checkpoint: {len(data['files'])} file(s), {pages} page(s) already done")
                return data
            except Exception as e:
                print(f"Could not load checkpoint: {e} -- starting fresh")
        return {"last_updated": None, "files": {}}

    def save(self) -> None:
        self.data["last_updated"] = datetime.now().isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    @staticmethod
    def key(group: str, classification: str, stem: str) -> str:
        return f"{group}|{classification}|{stem}"

    def file_entry(self, fkey: str) -> dict:
        return self.data["files"].get(fkey, {})

    def is_page_done(self, fkey: str, page: int) -> bool:
        return str(page) in self.file_entry(fkey).get("completed_pages", {})

    def init_file(self, fkey: str, total_pages: int) -> None:
        if fkey not in self.data["files"]:
            self.data["files"][fkey] = {
                "status": "in_progress", "total_pages": total_pages,
                "completed_pages": {}, "failed_pages": {},
                "started_at": datetime.now().isoformat(), "completed_at": None,
            }
            self.save()
        else:
            self.data["files"][fkey]["total_pages"] = total_pages

    def mark_page_done(self, fkey: str, page: int, out_dir: Path) -> None:
        entry = self.data["files"][fkey]
        entry["completed_pages"][str(page)] = {"output_dir": str(out_dir), "timestamp": datetime.now().isoformat()}
        entry["failed_pages"].pop(str(page), None)          # a retry that succeeds clears the old failure
        self.save()

    def mark_page_failed(self, fkey: str, page: int, error: str) -> None:
        self.data["files"][fkey]["failed_pages"][str(page)] = {"error": error, "timestamp": datetime.now().isoformat()}
        self.save()

    def mark_file_complete(self, fkey: str, item: dict, total_pages: int, out_dir: Path) -> None:
        entry = self.data["files"].get(fkey, {})
        entry.update({
            "status": "completed", "total_pages": total_pages,
            "completed_at": datetime.now().isoformat(), "output_dir": str(out_dir),
            "document_group_id": item.get("document_group_id", ""),
            "classification": item.get("classification", ""),
            "filename": item.get("filename", ""),
            **{k: item[k] for k in OPTIONAL_COLS if item.get(k)},
        })
        self.data["files"][fkey] = entry
        self.save()


# ============================================================ manifest -> work list

def build_work_items(cfg: Settings) -> list[dict]:
    import pandas as pd

    if not cfg.csv_path.exists():
        raise SetupError(f"CSV manifest not found: {cfg.csv_path}")
    df = pd.read_csv(cfg.csv_path)
    missing = REQUIRED_COLS - set(df.columns)
    if missing:
        raise SetupError(f"CSV is missing required columns: {sorted(missing)}")
    df["classification"] = df["classification"].astype(str).str.strip().str.upper()

    print(f"Loaded {len(df)} row(s) from {cfg.csv_path.name}")
    print(f"  Document groups : {df['document_group_id'].nunique()}")
    print(f"  Classifications : {sorted(df['classification'].unique())}")

    items: list[dict] = []
    for _, row in df.iterrows():
        group = str(row["document_group_id"]).strip()
        filename = str(row["filename"]).strip()
        classification = str(row["classification"]).strip().upper()

        if cfg.doc_group_filter and group != cfg.doc_group_filter:
            continue
        if cfg.classification_filter and classification != cfg.classification_filter.upper():
            continue

        pdf_path = cfg.data_dir / group / filename
        if not pdf_path.exists():
            print(f"  File not found, skipping: {pdf_path}")
            continue

        meta = {c: str(row[c]).strip() for c in OPTIONAL_COLS
                if c in df.columns and pd.notna(row.get(c)) and str(row.get(c)).strip()}
        items.append({"document_group_id": group, "filename": filename, "filename_stem": Path(filename).stem,
                      "classification": classification, "pdf_path": pdf_path, **meta})

    if cfg.limit:
        seen: set[str] = set()
        limited = []
        for it in items:
            seen.add(it["document_group_id"])
            limited.append(it)
            if len(seen) >= cfg.limit:
                break
        items = limited

    print(f"Work list: {len(items)} PDF file(s)")
    for it in items:
        print(f"  [{it['classification']}] {it['document_group_id']} / {it['filename']}")
    return items


# ============================================================ MonkeyOCR repo + weights

def _has_weights(repo: Path) -> bool:
    return any(d.is_dir() and any(d.iterdir()) for d in (repo / "model_weight", repo / "weights"))


def _copy_with_progress(src: Path, dst: Path) -> None:
    from tqdm import tqdm
    files = [p for p in src.rglob("*") if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    print(f"  Files to copy : {len(files):,}\n  Total size    : {total / 1024**3:.2f} GB\n")
    dst.mkdir(parents=True, exist_ok=True)
    copied = 0
    bar = tqdm(files, unit="file", desc="  Copying", dynamic_ncols=True)
    for f in bar:
        target = dst / f.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)
        copied += f.stat().st_size
        bar.set_postfix({"copied": f"{copied / 1024**3:.2f} GB", "file": f.name[:35]})
    bar.close()


def prepare_monkeyocr(cfg: Settings) -> Path:
    """Return the MonkeyOCR repo folder to run parse.py from (optionally a fast local copy)."""
    repo = cfg.monkeyocr_path
    if not (repo / "parse.py").exists():
        if not cfg.monkeyocr_auto_clone:
            raise SetupError(f"MonkeyOCR repo not found: {repo}\n"
                             f"  git clone {cfg.monkeyocr_repo_url} \"{repo}\"   (or set MONKEYOCR_AUTO_CLONE=true)")
        if shutil.which("git") is None:
            raise SetupError("git is not on PATH, cannot clone MonkeyOCR")
        print(f"Cloning MonkeyOCR into {repo} ...")
        repo.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", cfg.monkeyocr_repo_url, str(repo)], check=True)

    if not _has_weights(repo):
        raise SetupError(f"MonkeyOCR weights not found under {repo} (model_weight/ or weights/).\n"
                         f"  cd \"{repo}\" && {cfg.monkeyocr_python} tools/download_model.py -n {cfg.monkeyocr_model}")

    local = cfg.monkeyocr_local_copy
    if local:
        if (local / "parse.py").exists() and _has_weights(local):
            print(f"Local copy already exists - skipping copy: {local}")
        else:
            print("Copying MonkeyOCR repo + weights to the fast local copy (once per session)\n")
            t0 = time.time()
            _copy_with_progress(repo, local)
            print(f"\nCopy complete in {time.time() - t0:.0f}s")
        repo = local
    print(f"  MONKEYOCR_PATH : {repo}")
    cfg.monkeyocr_config_file = _write_monkeyocr_config(cfg, repo)
    if cfg.monkeyocr_config_file:
        print(f"  Backend        : {cfg.monkeyocr_backend} (config: {cfg.monkeyocr_config_file})")
    return repo


# Runs parse.py with a FlashAttention fallback; see monkeyocr_runner.py.
RUNNER = Path(__file__).resolve().parent / "monkeyocr_runner.py"


def _write_monkeyocr_config(cfg: Settings, repo: Path) -> Path | None:
    """Copy MonkeyOCR's model_configs.yaml with the chosen backend, outside the clone, so a fresh clone keeps
    working. Paths inside it stay relative to the MonkeyOCR folder, which is where parse.py runs."""
    if not cfg.monkeyocr_backend:
        return None
    src = repo / "model_configs.yaml"
    if not src.exists():
        raise SetupError(f"MonkeyOCR config not found: {src}")
    text, n = re.subn(r"(?m)^(\s*backend:\s*)[^\s#]+", rf"\g<1>{cfg.monkeyocr_backend}",
                      src.read_text(encoding="utf-8"), count=1)
    if n != 1:
        raise SetupError(f"Could not find the chat_config backend line in {src}")
    dst = cfg.output_dir / "monkeyocr_config.yaml"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8")
    return dst


# ============================================================ OCR loop

def _run_monkeyocr(cfg: Settings, repo: Path, page_png: Path, temp_dir: Path) -> None:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    cmd = [cfg.monkeyocr_python, str(RUNNER), str(page_png), "-o", str(temp_dir)]
    if cfg.monkeyocr_config_file:
        cmd += ["-c", str(cfg.monkeyocr_config_file)]
    result = subprocess.run(
        cmd, cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=cfg.ocr_page_timeout,
    )
    if result.returncode != 0:
        raise RuntimeError(_error_summary(f"{result.stdout}\n{result.stderr}") or "parse.py failed")


def _error_summary(output: str, limit: int = 1500) -> str:
    """MonkeyOCR often prints warnings after the real error, so the last few hundred characters can miss it.
    Prefer the last traceback, then the last lines that name an error, then the tail."""
    lines = [l for l in output.strip().splitlines() if l.strip()]
    starts = [i for i, l in enumerate(lines) if l.startswith("Traceback")]
    if starts:
        return "\n".join(lines[starts[-1]:])[-limit:]
    errors = [l for l in lines if re.search(r"\b[A-Za-z]*Error\b|\bERROR\b", l)]
    if errors:
        return "\n".join(errors[-5:])[-limit:]
    return "\n".join(lines[-15:])[-limit:]


def _move_outputs(temp_dir: Path, page_dir: Path) -> None:
    """MonkeyOCR may nest its output one level deeper (named after the image) - flatten it."""
    nested = list(temp_dir.iterdir())
    src = nested[0] if len(nested) == 1 and nested[0].is_dir() else temp_dir
    for path in src.iterdir():
        dest = page_dir / path.name
        if dest.exists():
            shutil.rmtree(dest) if dest.is_dir() else dest.unlink()
        shutil.move(str(path), str(dest))
    shutil.rmtree(temp_dir, ignore_errors=True)


def run_ocr(cfg: Settings, work_items: list[dict], repo: Path) -> dict:
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz

    cp = OcrCheckpoint(cfg.ocr_checkpoint)
    zoom = cfg.dpi / 72
    stats = dict(files_done=0, files_skip=0, pages_done=0, pages_skip=0, pages_failed=0)

    print("=" * 10 + "\nPHASE 1 - OCR\n" + "=" * 10)

    for item in work_items:
        group, filename = item["document_group_id"], item["filename"]
        stem, classification, pdf_path = item["filename_stem"], item["classification"], item["pdf_path"]
        fkey = cp.key(group, classification, stem)

        file_out = cfg.output_dir / classification / group / stem
        file_out.mkdir(parents=True, exist_ok=True)

        print(f"\n{'=' * 70}\n[PDF] {group} / {filename}")
        print(f"   Classification : {classification}\n   PDF path       : {pdf_path}\n   Output dir     : {file_out}\n{'=' * 70}")

        entry = cp.file_entry(fkey)
        if entry.get("status") == "completed":
            print(f"   SKIP - fully completed at {entry.get('completed_at', '?')}")
            stats["files_skip"] += 1
            continue

        try:
            doc = fitz.open(str(pdf_path))
        except Exception as e:
            print(f"   Cannot open PDF: {e}")
            continue

        total_pages = len(doc)
        print(f"   Total pages : {total_pages}")
        cp.init_file(fkey, total_pages)
        done = skip = failed = 0

        for page_idx in range(total_pages):
            page_num = page_idx + 1
            if cp.is_page_done(fkey, page_num):
                print(f"   page {page_num:>4}/{total_pages} SKIP (cached)")
                skip += 1
                stats["pages_skip"] += 1
                continue

            print(f"\n   page {page_num:>4}/{total_pages} - processing...")
            page_dir = file_out / f"page_{page_num}"
            page_dir.mkdir(parents=True, exist_ok=True)

            # Step A: rasterise one page
            try:
                page = doc.load_page(page_idx)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                page_png = page_dir / "page.png"
                pix.save(str(page_png))
                del pix, page
                print(f"            saved {page_png.name}")
            except Exception as e:
                err = f"Rasterise failed: {e}"
                print(f"            ERROR {err}")
                cp.mark_page_failed(fkey, page_num, err)
                failed += 1
                stats["pages_failed"] += 1
                continue

            # Step B: MonkeyOCR
            temp_dir = page_dir / "_temp_ocr"
            temp_dir.mkdir(parents=True, exist_ok=True)
            try:
                _run_monkeyocr(cfg, repo, page_png, temp_dir)
                _move_outputs(temp_dir, page_dir)

                md_files = list(page_dir.glob("*.md"))
                if md_files:
                    for line in md_files[0].read_text(encoding="utf-8").splitlines():
                        if line.strip():
                            print(f"            preview: {line.strip()[:100]}")
                            break
                else:
                    raise RuntimeError("MonkeyOCR finished but produced no .md file")

                cp.mark_page_done(fkey, page_num, page_dir)
                print(f"            OK page {page_num} complete -> {page_dir.name}/")
                done += 1
                stats["pages_done"] += 1
            except Exception as e:
                err = str(e)[-300:]
                print(f"            ERROR MonkeyOCR failed: {err}")
                shutil.rmtree(temp_dir, ignore_errors=True)
                cp.mark_page_failed(fkey, page_num, err)
                failed += 1
                stats["pages_failed"] += 1

        doc.close()

        n_done = len(cp.data["files"][fkey]["completed_pages"])
        n_failed = len(cp.data["files"][fkey]["failed_pages"])
        if n_done == total_pages:
            cp.mark_file_complete(fkey, item, total_pages, file_out)
            print(f"\n   FILE COMPLETE: {n_done}/{total_pages} pages")
            stats["files_done"] += 1
        else:
            cp.data["files"][fkey]["total_pages"] = total_pages
            cp.save()
            print(f"\n   PARTIAL: {n_done} done, {n_failed} failed / {total_pages} total")
        print(f"   Pages this file - done: {done}  skip: {skip}  failed: {failed}")

    print("\n" + "=" * 70 + "\nPHASE 1 OCR - COMPLETE\n" + "=" * 70)
    print(f"  Files completed  : {stats['files_done']}\n  Files skipped    : {stats['files_skip']}")
    print(f"  Pages OCR done   : {stats['pages_done']}\n  Pages skipped    : {stats['pages_skip']}")
    print(f"  Pages failed     : {stats['pages_failed']}\n  Checkpoint saved : {cfg.ocr_checkpoint}\n" + "=" * 70)
    return stats


# ============================================================ CLI

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Phase 1 OCR (MonkeyOCR) - settings come from .env")
    ap.add_argument("--env-file", help="path to the .env file (default: ./.env or next to this script)")
    ap.add_argument("--root", help="override PHASE1_ROOT")
    ap.add_argument("--limit", type=int, help="override OCR_LIMIT (document groups)")
    ap.add_argument("--doc-group", help="override DOC_GROUP_FILTER")
    ap.add_argument("--classification", help="override CLASSIFICATION_FILTER")
    ap.add_argument("--dpi", type=int, help="override OCR_DPI")
    ap.add_argument("--monkeyocr-path", help="override MONKEYOCR_PATH")
    ap.add_argument("--status", action="store_true", help="print checkpoint progress and exit")
    return ap


def main(argv: list[str] | None = None) -> int:
    setup_console()
    args = build_parser().parse_args(argv)
    try:
        cfg = load_settings(args.env_file, {
            "PHASE1_ROOT": args.root, "OCR_LIMIT": args.limit, "DOC_GROUP_FILTER": args.doc_group,
            "CLASSIFICATION_FILTER": args.classification, "OCR_DPI": args.dpi,
            "MONKEYOCR_PATH": args.monkeyocr_path,
        })
        if args.status:
            print_checkpoint_status(cfg.ocr_checkpoint, "OCR checkpoint")
            return 0
        cfg.describe("Phase 1 OCR configuration")
        cfg.output_dir.mkdir(parents=True, exist_ok=True)
        cfg.checkpoint_dir.mkdir(parents=True, exist_ok=True)

        work_items = build_work_items(cfg)
        if not work_items:
            raise SetupError("Nothing to process: the work list is empty (check the CSV, DATA_DIR and filters).")
        repo = prepare_monkeyocr(cfg)
        stats = run_ocr(cfg, work_items, repo)
    except SetupError as e:
        print(f"\n[ERROR] {e}")
        return 2
    return 1 if stats["pages_failed"] else 0


if __name__ == "__main__":
    sys.exit(main())