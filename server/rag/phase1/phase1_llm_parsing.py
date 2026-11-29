#!/usr/bin/env python3
"""
phase1_llm_parsing.py — Phase 1 LLM parsing & content extraction (script version of
phase1_llm_parsing.ipynb).

Reads  : checkpoint/ocr_checkpoint.json + output/{classification}/{group}/{stem}/page_{N}/
Writes : content_extraction/{classification}/{group}/{stem}/page_{N}/processed_content.txt + metadata.json
         (+ toc.json at file level when a table of contents is found)

All settings come from .env (see .env.example and phase1_config.py).

    python phase1_llm_parsing.py                    # TABLE_PARSE_MODE from .env (text | llm)
    python phase1_llm_parsing.py --table-mode llm
    python phase1_llm_parsing.py --limit-pages 2    # only the first 2 pages of each file (smoke test)
    python phase1_llm_parsing.py --status
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from phase1_config import SetupError, Settings, load_settings, print_checkpoint_status, setup_console

ALWAYS_SCRIPTS = ["general_processor.py", "general_content_extractor.py", "html_table_converter.py"]
LLM_SCRIPTS = ["llm_table_normalizer.py"]


# ============================================================ checkpoint

class ExtractionCheckpoint:
    def __init__(self, path: Path, table_mode: str):
        self.path = path
        self.table_mode = table_mode
        self.data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                total = sum(len(v.get("completed_pages", {})) for v in data["files"].values())
                print(f"Extraction checkpoint: {len(data['files'])} file(s), {total} page(s) done")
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

    def status(self, fkey: str) -> str | None:
        return self.data["files"].get(fkey, {}).get("status")

    def is_page_done(self, fkey: str, page: int) -> bool:
        return str(page) in self.data["files"].get(fkey, {}).get("completed_pages", {})

    def _entry(self, fkey: str) -> dict:
        return self.data["files"].setdefault(fkey, {"status": "in_progress", "completed_pages": {},
                                                    "failed_pages": {}, "started_at": datetime.now().isoformat()})

    def mark_page_done(self, fkey: str, page: int, out_dir: Path) -> None:
        entry = self._entry(fkey)
        entry["completed_pages"][str(page)] = {"output_dir": str(out_dir), "timestamp": datetime.now().isoformat()}
        entry.setdefault("failed_pages", {}).pop(str(page), None)
        self.save()

    def mark_page_failed(self, fkey: str, page: int, error: str) -> None:
        entry = self._entry(fkey)
        entry.setdefault("failed_pages", {})[str(page)] = {"error": error, "timestamp": datetime.now().isoformat()}
        self.save()

    def mark_file_complete(self, fkey: str, total_pages: int, group: str, stem: str,
                           classification: str, use_toc_nav: bool) -> None:
        entry = self.data["files"].get(fkey, {})
        entry.update({"status": "completed", "total_pages": total_pages, "completed_at": datetime.now().isoformat(),
                      "document_group_id": group, "filename": stem, "classification": classification,
                      "use_toc_nav": use_toc_nav, "table_parse_mode": self.table_mode})
        self.data["files"][fkey] = entry
        self.save()


# ============================================================ inputs

def check_helper_scripts(cfg: Settings) -> None:
    need = ALWAYS_SCRIPTS + (LLM_SCRIPTS if cfg.table_parse_mode == "llm" else [])
    missing = [s for s in need if not (cfg.scripts_dir / s).exists()]
    if missing:
        raise SetupError(f"Missing helper script(s) in {cfg.scripts_dir}: {', '.join(missing)}")
    if str(cfg.scripts_dir) not in sys.path:
        sys.path.insert(0, str(cfg.scripts_dir))


def load_inputs(cfg: Settings) -> tuple[dict, dict]:
    """OCR checkpoint + CSV lookup {(group, stem): row dict}."""
    import pandas as pd

    if not cfg.ocr_checkpoint.exists():
        raise SetupError(f"OCR checkpoint not found: {cfg.ocr_checkpoint}\nRun phase1_ocr.py first.")
    ocr_cp = json.loads(cfg.ocr_checkpoint.read_text(encoding="utf-8"))
    completed = [k for k, v in ocr_cp["files"].items() if v.get("status") == "completed"]
    print(f"OCR checkpoint : {len(ocr_cp['files'])} total, {len(completed)} completed")

    if not cfg.csv_path.exists():
        raise SetupError(f"CSV manifest not found: {cfg.csv_path}")
    df = pd.read_csv(cfg.csv_path)
    df["classification"] = df["classification"].astype(str).str.strip().str.upper()
    lookup = {}
    for _, row in df.iterrows():
        key = (str(row["document_group_id"]).strip(), Path(str(row["filename"]).strip()).stem)
        lookup[key] = {c: (str(row[c]).strip() if pd.notna(row.get(c)) else "") for c in df.columns}
    print(f"CSV manifest   : {len(lookup)} file entries")
    return ocr_cp, lookup


def build_work_items(cfg: Settings, ocr_cp: dict, csv_lookup: dict, ext_cp: ExtractionCheckpoint) -> list[dict]:
    items = []
    for ocr_key, entry in ocr_cp["files"].items():
        if entry.get("status") != "completed":
            continue
        group, classification, stem = ocr_key.split("|", 2)
        if cfg.doc_group_filter and group != cfg.doc_group_filter:
            continue
        if cfg.classification_filter and classification != cfg.classification_filter.upper():
            continue

        file_ocr_dir = cfg.output_dir / classification / group / stem
        if not file_ocr_dir.exists():
            print(f"  OCR dir missing: {file_ocr_dir}")
            continue
        page_dirs = sorted((d for d in file_ocr_dir.iterdir() if d.is_dir() and d.name.startswith("page_")),
                           key=lambda d: int(d.name.split("_")[1]))
        if not page_dirs:
            print(f"  No page dirs: {file_ocr_dir}")
            continue
        if cfg.parse_max_pages:
            page_dirs = page_dirs[:cfg.parse_max_pages]

        items.append({"doc_group_id": group, "classification": classification, "filename_stem": stem,
                      "file_ocr_dir": file_ocr_dir, "page_dirs": page_dirs,
                      "csv_meta": csv_lookup.get((group, stem), {}), "ocr_key": ocr_key})

    print(f"Work list: {len(items)} file(s) ready for parsing")
    for w in items:
        fkey = ext_cp.key(w["doc_group_id"], w["classification"], w["filename_stem"])
        print(f"  [{w['classification']}] {w['doc_group_id']}/{w['filename_stem']} "
              f"| {len(w['page_dirs'])} pages | {ext_cp.status(fkey) or 'not started'}")
    return items


# ============================================================ LLM (llm mode only)

def load_llm(cfg: Settings):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    cfg.llm_cache_path.mkdir(parents=True, exist_ok=True)
    print(f"Loading {cfg.llm_model_name} from HuggingFace -> {cfg.llm_cache_path} ...")
    tokenizer = AutoTokenizer.from_pretrained(cfg.llm_model_name, cache_dir=str(cfg.llm_cache_path),
                                              trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(cfg.llm_model_name, device_map="auto",
                                                 cache_dir=str(cfg.llm_cache_path),
                                                 torch_dtype=torch.float16, trust_remote_code=True)
    model.eval()
    torch.backends.cuda.matmul.allow_tf32 = True
    print(f"Model loaded on: {next(model.parameters()).device}\nLLM ready")
    return model, tokenizer


# ============================================================ extraction loop

def run_extraction(cfg: Settings, work_items: list[dict], ext_cp: ExtractionCheckpoint, model, tokenizer) -> dict:
    from tqdm import tqdm

    # helper modules live in cfg.scripts_dir (already on sys.path)
    from general_processor import (clean_markdown, detect_toc_pages, extract_images_from_markdown,
                                   find_md_file, should_use_toc_nav)
    from general_content_extractor import GeneralContentExtractor

    mode = cfg.table_parse_mode
    if mode == "text":
        from html_table_converter import convert_tables_in_markdown

        def parse_tables(md_text):
            return convert_tables_in_markdown(md_text)
    else:
        from llm_table_normalizer import normalize_tables_in_markdown

        def parse_tables(md_text):
            return normalize_tables_in_markdown(md_text, model, tokenizer, max_new_tokens=cfg.llm_max_new_tokens)

    print(f"Table parser: {mode}")
    stats = dict(files_done=0, files_skip=0, pages_done=0, pages_skip=0, pages_failed=0)
    print("=" * 70 + f"\nPHASE 1 - CONTENT EXTRACTION  [{mode.upper()} mode]\n" + "=" * 70)

    file_bar = tqdm(work_items, unit="file", desc="Files", dynamic_ncols=True)
    for work in file_bar:
        group, classification = work["doc_group_id"], work["classification"]
        stem, page_dirs, csv_meta = work["filename_stem"], work["page_dirs"], work["csv_meta"]
        fkey = ext_cp.key(group, classification, stem)
        file_bar.set_postfix({"doc": f"{group[:18]}/{stem[:16]}"})

        if ext_cp.status(fkey) == "completed":
            tqdm.write(f"SKIP (done): {group}/{stem}")
            stats["files_skip"] += 1
            continue

        tqdm.write("=" * 70)
        tqdm.write(f"[{classification}] {group} / {stem}")
        tqdm.write(f"  Pages: {len(page_dirs)}  |  Table mode: {mode}")

        # A: TOC detection
        toc_page_nums, toc_headings = detect_toc_pages(page_dirs, check_first_n=cfg.toc_check_first_n)
        use_toc_nav, toc_page_texts = False, {}
        if toc_page_nums:
            tqdm.write(f"  TOC pages: {toc_page_nums} | {len(toc_headings)} heading(s)")
            for pg in toc_page_nums:
                md = find_md_file(work["file_ocr_dir"] / f"page_{pg}")
                if md:
                    try:
                        toc_page_texts[pg] = md.read_text(encoding="utf-8")
                    except Exception:
                        pass
            use_toc_nav = should_use_toc_nav(toc_headings, page_dirs, threshold=cfg.toc_nav_threshold)
        else:
            tqdm.write("  No TOC detected")

        # B: per-page processing
        extractor = GeneralContentExtractor(output_root=cfg.extraction_dir, csv_metadata=csv_meta)
        pdone = pskip = pfail = 0
        page_bar = tqdm(page_dirs, unit="pg", desc=f"  [{stem[:20]}]", dynamic_ncols=True, leave=False)

        for page_dir in page_bar:
            page_num = int(page_dir.name.split("_")[1])

            if page_num in toc_page_nums:                      # TOC pages go to toc.json
                page_bar.set_postfix({"p": page_num, "status": "TOC->skip"})
                pskip += 1
                stats["pages_skip"] += 1
                continue
            if ext_cp.is_page_done(fkey, page_num):
                page_bar.set_postfix({"p": page_num, "status": "cached"})
                pskip += 1
                stats["pages_skip"] += 1
                continue

            try:
                md_file = find_md_file(page_dir)
                if md_file is None:
                    raise FileNotFoundError(f"No markdown in {page_dir}")
                raw_md = md_file.read_text(encoding="utf-8")

                md_no_imgs, image_records = extract_images_from_markdown(raw_md, page_dir)
                md_no_tables, table_records = parse_tables(md_no_imgs)
                cleaned_md = clean_markdown(md_no_tables)

                extractor.process_page(
                    document_group_id=group, filename_stem=stem, classification=classification,
                    page_num=page_num, ocr_page_dir=page_dir, cleaned_md=cleaned_md,
                    image_records=image_records, table_records=table_records,
                    toc_page_nums=toc_page_nums, use_toc_nav=use_toc_nav, toc_headings=toc_headings,
                )
                out_dir = cfg.extraction_dir / classification / group / stem / f"page_{page_num}"
                ext_cp.mark_page_done(fkey, page_num, out_dir)
                page_bar.set_postfix({"p": page_num, "status": "done"})
                pdone += 1
                stats["pages_done"] += 1
            except Exception as e:
                err = str(e)[:300]
                tqdm.write(f"    p{page_num} FAILED: {err}")
                ext_cp.mark_page_failed(fkey, page_num, err)
                pfail += 1
                stats["pages_failed"] += 1
        page_bar.close()

        # C: toc.json
        if toc_page_nums:
            extractor.write_toc_json(
                document_group_id=group, filename_stem=stem, classification=classification,
                toc_page_nums=toc_page_nums, toc_headings=toc_headings,
                use_toc_nav=use_toc_nav, toc_page_texts=toc_page_texts,
            )

        # D: finalise
        entry = ext_cp.data["files"].get(fkey, {})
        done_count, failed_count = len(entry.get("completed_pages", {})), len(entry.get("failed_pages", {}))
        body_pages = len(page_dirs) - len(toc_page_nums)
        if failed_count == 0:
            ext_cp.mark_file_complete(fkey, body_pages, group, stem, classification, use_toc_nav)
            tqdm.write(f"  File complete: {done_count}/{body_pages} body pages")
            stats["files_done"] += 1
        else:
            ext_cp.save()
            tqdm.write(f"  Partial: {done_count} done, {failed_count} failed / {body_pages} body pages")
        tqdm.write(f"  Pages -- done: {pdone}  skipped: {pskip}  failed: {pfail}")
    file_bar.close()

    print("\n" + "=" * 70 + "\nPHASE 1 CONTENT EXTRACTION - COMPLETE\n" + "=" * 70)
    print(f"  Mode             : {mode}\n  Files completed  : {stats['files_done']}\n  Files skipped    : {stats['files_skip']}")
    print(f"  Pages done       : {stats['pages_done']}\n  Pages skipped    : {stats['pages_skip']}")
    print(f"  Pages failed     : {stats['pages_failed']}\n  Checkpoint       : {cfg.extraction_checkpoint}\n" + "=" * 70)
    return stats


# ============================================================ CLI

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Phase 1 parsing & content extraction - settings come from .env")
    ap.add_argument("--env-file", help="path to the .env file (default: ./.env or next to this script)")
    ap.add_argument("--root", help="override PHASE1_ROOT")
    ap.add_argument("--table-mode", choices=("text", "llm"), help="override TABLE_PARSE_MODE")
    ap.add_argument("--doc-group", help="override DOC_GROUP_FILTER")
    ap.add_argument("--classification", help="override CLASSIFICATION_FILTER")
    ap.add_argument("--limit-pages", type=int, help="override PARSE_MAX_PAGES (first N pages of each file)")
    ap.add_argument("--status", action="store_true", help="print checkpoint progress and exit")
    return ap


def main(argv: list[str] | None = None) -> int:
    setup_console()
    args = build_parser().parse_args(argv)
    try:
        cfg = load_settings(args.env_file, {
            "PHASE1_ROOT": args.root, "TABLE_PARSE_MODE": args.table_mode, "DOC_GROUP_FILTER": args.doc_group,
            "CLASSIFICATION_FILTER": args.classification, "PARSE_MAX_PAGES": args.limit_pages,
        })
        if args.status:
            print_checkpoint_status(cfg.extraction_checkpoint, "Extraction checkpoint")
            return 0
        cfg.describe(f"Phase 1 parsing configuration  [mode: {cfg.table_parse_mode}]")
        check_helper_scripts(cfg)
        cfg.extraction_dir.mkdir(parents=True, exist_ok=True)
        cfg.checkpoint_dir.mkdir(parents=True, exist_ok=True)

        ocr_cp, csv_lookup = load_inputs(cfg)
        ext_cp = ExtractionCheckpoint(cfg.extraction_checkpoint, cfg.table_parse_mode)
        work_items = build_work_items(cfg, ocr_cp, csv_lookup, ext_cp)
        if not work_items:
            raise SetupError("Nothing to parse: no OCR-completed files match the filters.")

        model = tokenizer = None
        if cfg.table_parse_mode == "llm":
            model, tokenizer = load_llm(cfg)
        stats = run_extraction(cfg, work_items, ext_cp, model, tokenizer)
    except SetupError as e:
        print(f"\n[ERROR] {e}")
        return 2
    return 1 if stats["pages_failed"] else 0


if __name__ == "__main__":
    sys.exit(main())