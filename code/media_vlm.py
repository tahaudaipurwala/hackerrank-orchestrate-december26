import io, json, os
from typing import Any
import cv2
from PIL import Image
from google import genai
from google.genai import types

class MediaInspector:
    def __init__(self, dataset_dir: str = "dataset", cache_path: str = "code/cache/media_cache.json", model_name: str = "gemini-3.5-flash-lite"):
        self.dataset_dir = dataset_dir
        self.cache_path = cache_path
        self.model_name = model_name
        self.client = genai.Client(http_options=types.HttpOptions(timeout=30000))
        self.cache: dict[str, dict[str, Any]] = json.load(open(cache_path, encoding="utf-8")) if os.path.exists(cache_path) else {}

    def _save_cache(self) -> None:
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        with open(self.cache_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(self.cache, f, indent=2, ensure_ascii=False)

    def _extract_video_frames(self, full_path: str) -> list[tuple[str, bytes]]:
        cap = cv2.VideoCapture(full_path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration_sec = int(total_frames / fps) if fps > 0 else 0
        # Sample key moments (0s, 3s, 6s, 10s, 14s) to keep token usage minimal while preserving exact timestamps
        sample_secs = [s for s in (0, 3, 6, 10, 14) if s <= max(duration_sec, 0)] or [0]
        frames: list[tuple[str, bytes]] = []
        for sec in sample_secs:
            cap.set(cv2.CAP_PROP_POS_FRAMES, min(int(sec * fps), max(total_frames - 1, 0)))
            ok, frame = cap.read()
            if not ok:
                continue
            pil_img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            pil_img.thumbnail((448, 448))
            buf = io.BytesIO()
            pil_img.save(buf, format="JPEG", quality=75)
            frames.append((f"00:{sec:02d}", buf.getvalue()))
        cap.release()
        return frames

    def inspect_media(self, media_path: str, usage_tracker: dict[str, Any]) -> dict[str, Any]:
        if not media_path:
            return {"media_path": "", "summary": "Text-only ad; no local image or video attachment."}
        if media_path in self.cache:
            return self.cache[media_path]
        full_path = os.path.join(self.dataset_dir, media_path)
        if not os.path.exists(full_path):
            return {"media_path": media_path, "summary": f"Media file missing at {media_path}"}
        ext = os.path.splitext(full_path)[1].lower()
        parts: list[Any] = []
        if ext in (".jpg", ".jpeg", ".png", ".webp"):
            pil_img = Image.open(full_path).convert("RGB")
            pil_img.thumbnail((640, 640))
            buf = io.BytesIO()
            pil_img.save(buf, format="JPEG", quality=80)
            parts.append("Briefly list exact on-screen text, headline/offer claims, product visuals, and any fine-print caveats in this ad image:")
            parts.append(types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg"))
        elif ext in (".mp4", ".mov", ".avi"):
            frames = self._extract_video_frames(full_path)
            parts.append("Briefly describe the scene, product demo timing, and exact on-screen text at each timestamp:")
            for ts_label, jpg_bytes in frames:
                parts.append(f"Timestamp {ts_label}:")
                parts.append(types.Part.from_bytes(data=jpg_bytes, mime_type="image/jpeg"))
        else:
            return {"media_path": media_path, "summary": f"Unsupported media format: {ext}"}

        resp = self.client.models.generate_content(
            model=self.model_name,
            contents=parts,
            config=types.GenerateContentConfig(temperature=0.1, max_output_tokens=300),
        )
        um = resp.usage_metadata
        if um:
            m = usage_tracker.setdefault(self.model_name, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
            m["calls"] += 1
            m["input_tokens"] += int(um.prompt_token_count or 0)
            m["output_tokens"] += int((um.candidates_token_count or 0) + (um.thoughts_token_count or 0))
        result = {"media_path": media_path, "summary": (resp.text or "").strip()}
        self.cache[media_path] = result
        self._save_cache()
        return result
