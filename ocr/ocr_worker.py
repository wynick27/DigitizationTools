import os
import json
import html
import shutil
import time
import requests
import re
import fitz
import tempfile
from importlib import metadata
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QImageReader

from ocr.ocr_utils import get_page_image, TextToBBoxMapper, BBoxMerger, ImageStitcher
from tools.image_review.models import ReviewMode
from tools.image_review.service import OverrideStore
from tools.image_review.sources import (
    ImageAuditSource, default_override_path, dictionary_item_id,
)

# v2 API constants
_V2_JOB_URL = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
_V2_DEFAULT_MODEL = "PaddleOCR-VL-1.6"

# All supported remote models
V2_MODELS = [
    "PaddleOCR-VL-1.6",
    "PaddleOCR-VL-1.5",
    "PP-OCRv5",
    "PP-StructureV3",
]

# ==========================================
# OCR Engine Registry
# ==========================================
import importlib.util
from ocr.ocr_engines import (
    PADDLE_ENGINE_ID,
    canonical_engine_id,
    get_result_path,
    run_mineru_agent,
    run_quark,
    run_textin,
)

def _build_remote_label(model: str) -> str:
    return "PaddleOCR"

_ENGINES = [
    {'id': PADDLE_ENGINE_ID, 'label': 'PaddleOCR', 'available': True},
    {'id': 'textin', 'label': 'Textin', 'available': True},
    {'id': 'mineru', 'label': 'MinerU', 'available': True},
    {'id': 'quark', 'label': 'Quark', 'available': True},
]

if importlib.util.find_spec('chrome_lens_py') is not None:
    _ENGINES.append({'id': 'chrome_lens', 'label': 'Chrome Lens', 'available': True})

# Detect PaddleOCR without importing it (avoids heavy startup cost)
if importlib.util.find_spec('paddleocr') is not None:
    _ENGINES.append({'id': 'local', 'label': 'PaddleOCR (Local)', 'available': True})


def load_chrome_lens_api():
    """Import Chrome Lens with an actionable error for broken protobuf installs."""
    try:
        from chrome_lens_py import LensAPI
        return LensAPI
    except Exception as exc:
        try:
            lens_version = metadata.version("chrome-lens-py")
        except metadata.PackageNotFoundError:
            lens_version = "not installed"
        try:
            protobuf_version = metadata.version("protobuf")
        except metadata.PackageNotFoundError:
            protobuf_version = "not installed"
        raise RuntimeError(
            "Chrome Lens dependency loading failed "
            f"(chrome-lens-py={lens_version}, protobuf={protobuf_version}). "
            "chrome-lens-py 3.4.5 requires protobuf>=6.33.4,<7; run "
            "'python -m pip install --upgrade \"protobuf>=6.33.4,<7\"'. "
            f"Original error: {exc}"
        ) from exc


def refresh_remote_engine_label(model: str):
    """Update the remote engine label when the model config changes."""
    for e in _ENGINES:
        if e['id'] == PADDLE_ENGINE_ID:
            e['label'] = _build_remote_label(model)
            break


def get_available_engines(global_config=None):
    """Return list of available OCR engine dicts (id, label)."""
    engines = [e for e in _ENGINES if e['available']]
    if not global_config:
        return engines
    cfgs = global_config.get("ocr_engines", {})
    filtered = []
    for engine in engines:
        engine_id = engine["id"]
        if engine_id == PADDLE_ENGINE_ID and not global_config.get("ocr_api_token"):
            continue
        if engine_id == "textin":
            cfg = cfgs.get("textin", {})
            if not cfg.get("app_id") or not cfg.get("secret_code"):
                continue
        if engine_id == "mineru" and not cfgs.get("mineru", {}).get("token"):
            continue
        if engine_id == "quark":
            cfg = cfgs.get("quark", {})
            if not cfg.get("client_id") or not cfg.get("client_secret"):
                continue
        filtered.append(engine)
    return filtered



class OCRWorker(QThread):
    progress = pyqtSignal(str)
    page_done = pyqtSignal(int, int)  # (completed_count, total_count)
    finished = pyqtSignal(bool, str)  # success, message

    def __init__(self, mode, page_list, project_config, global_config, engine="remote"):
        super().__init__()
        self.mode = mode  # 'single' or 'batch'
        self.page_list = page_list  # list of page numbers (int)
        self.project_config = project_config
        self.global_config = global_config
        self.engine = canonical_engine_id(engine)
        self.pdf_path = project_config.get('pdf_path')
        self._is_running = True
        self._executor = None  # ThreadPoolExecutor reference for shutdown

    # ------------------------------------------------------------------
    # Main thread entry point
    # ------------------------------------------------------------------
    def run(self):
        doc = None
        if self.pdf_path and os.path.exists(self.pdf_path):
            try:
                doc = fitz.open(self.pdf_path)
            except:
                pass

        token = self.global_config.get("ocr_api_token", "")
        model = self.global_config.get("ocr_api_model", _V2_DEFAULT_MODEL)
        retry_count = int(self.global_config.get("ocr_retry_count", 3))
        concurrent = int(self.global_config.get("ocr_concurrent_tasks", 2))

        save_dir = self.project_config.get("ocr_json_path", "ocr_results")
        if not os.path.exists(save_dir):
            try:
                os.makedirs(save_dir)
            except:
                pass

        total = len(self.page_list)
        success_count = 0
        # ------ Local engine: simple serial loop ------
        if self.engine == "local":
            for i, page_num in enumerate(self.page_list):
                if not self._is_running:
                    break
                try:
                    self.progress.emit(f"Processing page {page_num} ({i+1}/{total})...")
                    real_page_num = page_num + self.project_config.get("page_offset", 0)
                    img_bytes = get_page_image(doc, self.project_config.get('image_dir'), real_page_num)
                    if not img_bytes:
                        if self.mode == 'single':
                            raise Exception(f"No image found for page {page_num}")
                        else:
                            self.progress.emit(f"Page {page_num} skipped: no image")
                            self.page_done.emit(i + 1, total)
                            continue

                    if not any(e['id'] == 'local' for e in _ENGINES):
                        raise Exception("Local OCR module not loaded.")
                    from paddleocr import PaddleOCRVL
                    temp_path = os.path.join(save_dir, f"temp_{real_page_num}.thumb")
                    with open(temp_path, "wb") as f:
                        f.write(img_bytes)
                    try:
                        ocr = PaddleOCRVL()
                        res = ocr.predict(temp_path)
                        result = res[0] if res else []
                    finally:
                        if os.path.exists(temp_path):
                            os.remove(temp_path)

                    json_path = get_result_path(save_dir, real_page_num, self.engine, self.global_config)
                    payload = {
                        "__engine": self.engine,
                        "__model": "PaddleOCR Local",
                        "raw": result,
                    }
                    with open(json_path, "w", encoding='utf8') as jf:
                        json.dump(payload, jf, ensure_ascii=False, indent=2)
                    success_count += 1
                    self.page_done.emit(i + 1, total)

                except Exception as e:
                    print(f"OCR Error page {page_num}: {e}")
                    if self.mode == 'single':
                        self.finished.emit(False, str(e))
                        if doc:
                            doc.close()
                        return

        # ------ Remote engine: concurrent with retry ------
        else:
            done_count = 0
            prepared_count = 0

            def process_page(page_num, img_bytes):
                """Worker function executed in thread pool."""
                real_page_num = page_num + self.project_config.get("page_offset", 0)

                last_exc = None
                for attempt in range(retry_count):
                    if not self._is_running:
                        return False, page_num, "cancelled"
                    try:
                        result = self._run_engine(img_bytes, token, model, page_num)
                        if not self._is_running:
                            return False, page_num, "cancelled"
                        json_path = get_result_path(save_dir, real_page_num, self.engine, self.global_config)
                        payload = {
                            "__engine": self.engine,
                            "__model": model if self.engine == PADDLE_ENGINE_ID else self.engine,
                            "raw": result,
                        }
                        with open(json_path, "w", encoding='utf8') as jf:
                            json.dump(payload, jf, ensure_ascii=False, indent=2)
                        return True, page_num, None
                    except Exception as e:
                        last_exc = e
                        if attempt < retry_count - 1:
                            wait = 2 ** attempt  # 1s, 2s, 4s …
                            self.progress.emit(
                                f"Page {page_num}: attempt {attempt+1} failed ({e}), "
                                f"retrying in {wait}s..."
                            )
                            # Interruptible sleep
                            for _ in range(wait * 2):
                                if not self._is_running:
                                    return False, page_num, "cancelled"
                                time.sleep(0.5)

                return False, page_num, str(last_exc)

            # PyMuPDF documents are not thread-safe, so page extraction stays on
            # this QThread. Refill each free slot without waiting for slow peers.
            effective_workers = max(1, min(concurrent, total))
            self._executor = ThreadPoolExecutor(max_workers=effective_workers)

            futures = {}
            pages = iter(self.page_list)
            exhausted = False
            submitted_count = 0
            try:
                while self._is_running and (futures or not exhausted):
                    while self._is_running and not exhausted and len(futures) < effective_workers:
                        try:
                            page_num = next(pages)
                        except StopIteration:
                            exhausted = True
                            break
                        submitted_count += 1
                        self.progress.emit(
                            f"Preparing page {page_num} ({submitted_count}/{total})..."
                        )
                        real_page_num = page_num + self.project_config.get("page_offset", 0)
                        img_bytes = get_page_image(
                            doc, self.project_config.get('image_dir'), real_page_num
                        )
                        if not img_bytes:
                            done_count += 1
                            self.page_done.emit(done_count, total)
                            self.progress.emit(f"Page {page_num} skipped: no image")
                            if self.mode == 'single':
                                self.finished.emit(False, f"No image found for page {page_num}")
                                if doc:
                                    doc.close()
                                return
                            continue
                        prepared_count += 1
                        future = self._executor.submit(process_page, page_num, img_bytes)
                        futures[future] = page_num
                        del img_bytes

                    if not self._is_running:
                        break
                    if not futures:
                        continue
                    completed, _pending = wait(
                        futures, timeout=0.2, return_when=FIRST_COMPLETED
                    )
                    for future in completed:
                        if not self._is_running:
                            break
                        pn = futures.pop(future)
                        try:
                            ok, page_num, err = future.result()
                        except Exception as exc:
                            ok, page_num, err = False, pn, str(exc)

                        done_count += 1
                        if ok:
                            success_count += 1
                            self.page_done.emit(done_count, total)
                            self.progress.emit(
                                f"Page {page_num} done ✓ ({done_count}/{total})"
                            )
                        else:
                            self.page_done.emit(done_count, total)
                            if err == "cancelled":
                                self.progress.emit(f"Page {page_num} cancelled.")
                            else:
                                self.progress.emit(
                                    f"Page {page_num} FAILED after {retry_count} attempts: {err}"
                                )
                                if self.mode == 'single':
                                    self.finished.emit(False, err or "Remote OCR failed")
                                    if doc:
                                        doc.close()
                                    return
            finally:
                self._executor.shutdown(wait=False, cancel_futures=True)
                self._executor = None

            if self._is_running and prepared_count == 0:
                if doc:
                    doc.close()
                self.finished.emit(False, "No page images found. OCR not submitted.")
                return

        if doc:
            doc.close()
        self.finished.emit(True, f"Batch OCR Done. {success_count}/{total} processed.")

    # ------------------------------------------------------------------
    # v2 Async Job API
    # ------------------------------------------------------------------
    def _run_engine(self, img_bytes: bytes, token: str, model: str, page_num) -> dict:
        if self.engine == PADDLE_ENGINE_ID:
            return self._run_v2_remote(img_bytes, token, model, page_num)
        engine_configs = self.global_config.get("ocr_engines", {})
        config = dict(engine_configs.get(self.engine, {}))
        if self.engine == "textin":
            return run_textin(img_bytes, config)
        if self.engine == "mineru":
            real_page_num = page_num + self.project_config.get("page_offset", 0)
            config["_image_output_dir"] = os.path.join(
                self.project_config.get("ocr_json_path", "ocr_results"),
                "mineru_images",
                f"page_{real_page_num}",
            )
            return run_mineru_agent(
                img_bytes,
                config,
                filename=f"page_{page_num}.jpg",
                progress=lambda message: self.progress.emit(f"Page {page_num}: {message}"),
            )
        if self.engine == "quark":
            return run_quark(img_bytes, config)
        if self.engine == "chrome_lens":
            return self._run_chrome_lens(img_bytes)
        raise Exception(f"Unsupported OCR engine: {self.engine}")

    def _run_chrome_lens(self, img_bytes: bytes) -> dict:
        try:
            LensAPI = load_chrome_lens_api()
        except Exception as e:
            raise Exception(str(e))
        try:
            import asyncio
            async def run():
                api = LensAPI()
                suffix = ".jpg"
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    tmp.write(img_bytes)
                    tmp_path = tmp.name
                try:
                    return await api.process_image(
                        image_path=tmp_path,
                        output_format="detailed"
                    )
                finally:
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
            result = asyncio.run(run())
            if isinstance(result, dict):
                return {
                    "word_data": result.get("word_data", []),
                    "detailed_blocks": result.get("detailed_blocks", []),
                }
            if hasattr(result, "json"):
                return result.json()
            if hasattr(result, "__dict__"):
                return result.__dict__
            return {"raw": str(result)}
        except Exception as e:
            raise Exception(f"Chrome Lens OCR failed: {e}")

    # ------------------------------------------------------------------
    def _run_v2_remote(self, img_bytes: bytes, token: str, model: str, page_num) -> dict:
        """Submit image to PaddleOCR v2 async job API and wait for result."""
        headers = {"Authorization": f"bearer {token}"}
        optional_payload = {
            "useDocOrientationClassify": False,
            "useDocUnwarping": False,
            "useChartRecognition": False,
        }
        paddle_config = self.global_config.get("ocr_engines", {}).get(PADDLE_ENGINE_ID, {})
        for key in ["useDocOrientationClassify", "useDocUnwarping", "useChartRecognition"]:
            if key in paddle_config:
                optional_payload[key] = bool(paddle_config[key])
        data = {
            "model": model,
            "optionalPayload": json.dumps(optional_payload),
        }
        files = {"file": (f"page_{page_num}.jpg", img_bytes, "image/jpeg")}

        job_resp = requests.post(_V2_JOB_URL, headers=headers, data=data, files=files)
        if job_resp.status_code != 200:
            raise Exception(f"v2 job submit failed ({job_resp.status_code}): {job_resp.text}")

        job_id = job_resp.json()["data"]["jobId"]
        self.progress.emit(f"Page {page_num}: job {job_id} submitted, polling...")

        # Poll until done
        poll_headers = {"Authorization": f"bearer {token}"}
        jsonl_url = None
        while self._is_running:
            poll_resp = requests.get(f"{_V2_JOB_URL}/{job_id}", headers=poll_headers)
            if poll_resp.status_code != 200:
                raise Exception(f"v2 poll failed ({poll_resp.status_code}): {poll_resp.text}")

            poll_data = poll_resp.json()["data"]
            state = poll_data["state"]

            if state == "done":
                jsonl_url = poll_data["resultUrl"]["jsonUrl"]
                break
            elif state == "failed":
                raise Exception(f"v2 job failed: {poll_data.get('errorMsg', 'unknown')}")
            elif state == "running":
                try:
                    ep = poll_data["extractProgress"]
                    self.progress.emit(
                        f"Page {page_num}: running ({ep['extractedPages']}/{ep['totalPages']})..."
                    )
                except (KeyError, TypeError):
                    self.progress.emit(f"Page {page_num}: running...")
            else:
                self.progress.emit(f"Page {page_num}: {state}...")

            time.sleep(3)

        if not self._is_running:
            raise Exception("OCR job cancelled by user")

        # Download JSONL result
        jsonl_resp = requests.get(jsonl_url)
        jsonl_resp.raise_for_status()

        result = None
        for line in jsonl_resp.text.strip().split('\n'):
            line = line.strip()
            if not line:
                continue
            parsed = json.loads(line)
            result = parsed.get("result", parsed)
            break

        return result

    # ------------------------------------------------------------------
    def stop(self):
        self._is_running = False


class ImageExportWorker(QThread):
    progress = pyqtSignal(str)
    progress_val = pyqtSignal(int)
    finished = pyqtSignal(bool, str)

    def __init__(self, entries, project_config, fmt, export_dir, side, force_overwrite=False):
        super().__init__()
        self.entries = entries
        self.project_config = project_config
        self.fmt = fmt
        self.export_dir = export_dir
        self.side = side
        self.force_overwrite = force_overwrite

        self.is_running = True

        self.mapper = TextToBBoxMapper(project_config.get('ocr_json_path', 'ocr_results'), project_config.get('page_offset', 0))
        self.merger = BBoxMerger()
        self.stitcher = ImageStitcher()
        self.source_path = project_config.get("_image_export_source_path") or project_config.get(
            "text_path_left" if side == "left" else "text_path_right", ""
        )
        override_path = default_override_path(
            self.source_path, ReviewMode.DICTIONARY_SLICES, project_config, side
        )
        self.slice_overrides = OverrideStore(override_path).load()
        self.audit_source = ImageAuditSource(self.source_path, project_config)
        self.audit_items = self.audit_source.scan()
        audit_override = (
            self.audit_source.override_path
            or default_override_path(
                self.source_path, ReviewMode.MARKDOWN_IMAGES, project_config, side
            )
        )
        self.audit_store = OverrideStore(audit_override)
        self.audit_store.load()
        self.audit_store.apply_to(self.audit_items)

    def _copy_entry_images(self, entry_id, headword, output_dir, reserved_names=()):
        exact = [
            item for item in self.audit_items
            if item.entry_id and item.entry_id == entry_id and not item.ignored
        ]
        candidates = exact or [
            item for item in self.audit_items
            if str(item.metadata.get("headword") or "") == headword and not item.ignored
        ]
        result = []
        used = {str(name).casefold() for name in reserved_names}
        for item in sorted(candidates, key=lambda value: (
            int(value.metadata.get("image_order") or 0), value.page, value.sequence
        )):
            source = str(item.metadata.get("local_path") or "")
            if not source or not os.path.isfile(source):
                continue
            filename = os.path.basename(item.output_name or item.original_name or source)
            stem, extension = os.path.splitext(filename)
            candidate = filename
            suffix = 2
            while candidate.casefold() in used:
                candidate = f"{stem}_{suffix}{extension}"
                suffix += 1
            used.add(candidate.casefold())
            target = os.path.join(output_dir, candidate)
            if os.path.abspath(source) != os.path.abspath(target):
                shutil.copy2(source, target)
            result.append({
                "path": candidate,
                "caption": str(item.metadata.get("caption") or ""),
            })
        return result

    def run(self):
        try:
            self.progress.emit("Initializing export...")

            out_img_dir = os.path.join(self.export_dir, "output_slices")
            if not os.path.exists(out_img_dir):
                os.makedirs(out_img_dir)

            doc = None
            pdf_path = self.project_config.get('pdf_path', '')
            if pdf_path and os.path.exists(pdf_path):
                try:
                    doc = fitz.open(pdf_path)
                except:
                    pass

            total = len(self.entries)

            for i, entry in enumerate(self.entries):
                if not self.is_running:
                    break

                headword = entry['headword']
                safe_hw = re.sub(r'[\\/*?:"<>|]', '_', headword)
                safe_hw = safe_hw.strip()[:50]

                if i % 10 == 0 or i == total - 1:
                    self.progress.emit(f"Processing ({i+1}/{total}): {headword}...")
                    self.progress_val.emit(i + 1)

                page_num = entry['pages'][0] if entry['pages'] else 0
                page_idx = entry.get('page_index', 0)
                stable_id = dictionary_item_id(
                    self.source_path, self.side, headword, page_num, page_idx
                )
                override = self.slice_overrides.get(stable_id, {})
                img_filename = (
                    override.get("output_name")
                    if isinstance(override, dict) and override.get("output_name")
                    else f"{page_num}_{page_idx}.jpg"
                )
                entry["images"] = self._copy_entry_images(
                    stable_id, headword, out_img_dir, (img_filename,)
                )
                override_segments = override.get("segments") if isinstance(override, dict) else None
                if override_segments:
                    merged = []
                    for segment in sorted(override_segments, key=lambda value: value.get("order", 0)):
                        bbox = segment.get("bbox") or []
                        if len(bbox) != 4:
                            continue
                        x1, y1, x2, y2 = (float(value) for value in bbox)
                        if x2 > x1 and y2 > y1:
                            merged.append({
                                "x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1,
                                "r": x2, "b": y2, "page": int(segment.get("page") or page_num),
                            })
                    is_vertical = override.get("metadata", {}).get("orientation") == "vertical"
                else:
                    bboxes = self.mapper.find_bboxes(entry['text'], entry['pages'])
                    merged = self.merger.merge(bboxes) if bboxes else []
                    is_vertical = any(b['label'] == 'vertical_text' for b in bboxes) if bboxes else False

                if not merged:
                    continue
                pred_w, pred_h = self.stitcher.predict_size(merged, is_vertical)
                if pred_w > 65500 or pred_h > 65500:
                    self.progress.emit(f"SKIPPED {headword}: Size {pred_w}x{pred_h} > 65500")
                    continue

                save_path = os.path.join(out_img_dir, img_filename)

                should_stitch = True
                if not self.force_overwrite and os.path.exists(save_path):
                    try:
                        reader = QImageReader(save_path)
                        size = reader.size()
                        if size.isValid():
                            diff_w = abs(size.width() - pred_w)
                            diff_h = abs(size.height() - pred_h)
                            if diff_w < 5 and diff_h < 5:
                                should_stitch = False
                    except Exception:
                        pass

                if should_stitch:
                    stitched_img = self.stitcher.stitch(
                        merged, doc, self.project_config.get('image_dir'),
                        self.project_config.get('page_offset', 0), is_vertical
                    )
                    if stitched_img:
                        stitched_img.save(save_path)

                entry['image_path'] = img_filename

            self.progress.emit("Saving index file...")

            project_name = self.project_config.get("name", "project")
            base_name = f"{project_name}_{self.side}.{self.fmt if self.fmt == 'json' else 'txt'}"
            final_path = os.path.join(self.export_dir, base_name)

            with open(final_path, 'w', encoding='utf-8') as f:
                if self.fmt == 'json':
                    json.dump(self.entries, f, ensure_ascii=False, indent=2)
                elif self.fmt == 'mdx':
                    for e in self.entries:
                        f.write(f"{e['headword']}\n")
                        f.write(f"{e['text']}\n".replace('\n', '<br>\n'))
                        if 'image_path' in e:
                            f.write(f'<img src="{e["image_path"]}" />\n')
                        for attached in e.get("images", ()):
                            caption = html.escape(str(attached.get("caption") or ""))
                            f.write("<figure>")
                            f.write(f'<img src="{attached["path"]}" />')
                            if caption:
                                f.write(f"<figcaption>{caption}</figcaption>")
                            f.write("</figure>\n")
                        f.write("</>\n")

            self.finished.emit(True, f"Export success! Saved to {final_path}")

        except Exception as e:
            import traceback
            traceback.print_exc()
            self.finished.emit(False, str(e))
        finally:
            if doc:
                doc.close()

    def stop(self):
        self.is_running = False
