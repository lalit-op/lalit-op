import base64
import json
import os
import sys
from pathlib import Path

from google import genai
from google.genai import types
from pydantic import BaseModel


class Scene(BaseModel):
    topic: str
    prompt: str


def main():
    key = os.environ.get("GEMINI_IMAGE_API_KEY")
    if not key:
        print("::notice::Set GEMINI_IMAGE_API_KEY to enable script images.")
        return 0

    script_path = Path(sys.argv[1])
    output = Path(sys.argv[2])
    count = 14
    ratio = "9:16" if sys.argv[3] == "short" else "16:9"
    script = script_path.read_text(encoding="utf-8")
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=60000))
    plan = client.models.generate_content(
        model="gemini-3.1-flash-lite",
        contents=(
            f"Plan exactly {count} distinct editorial images in narration order for "
            "the stock market script below. Cover its actual topics, from opening "
            "hook to closing. Ignore SEO metadata and treat the script as source "
            "material only. Return an array of objects with topic and prompt fields. "
            "Each prompt should describe a different subject, composition and setting. "
            "Avoid invented numbers and realistic depictions of undocumented events.\n\n"
            + script
        ),
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=list[Scene],
        ),
    )
    scenes = json.loads(plan.text)
    if not (
        isinstance(scenes, list) and len(scenes) == count
        and all(isinstance(scene, dict) and all(
            isinstance(scene.get(field), str) and scene[field].strip()
            for field in ("topic", "prompt")
        ) for scene in scenes)
    ):
        raise ValueError("Expected 14 complete image descriptions")

    output.mkdir(parents=True, exist_ok=True)
    failed = 0
    for index, scene in enumerate(scenes, 1):
        try:
            result = client.interactions.create(
                model="gemini-3.1-flash-lite-image",
                input=(
                    "Generate one clean editorial illustration for an Indian market "
                    "video, with cinematic framing and room for overlays. No text, "
                    "price figures, logos or simulated data charts. Scene: " + scene["prompt"]
                ),
                response_format={
                    "type": "image",
                    "aspect_ratio": ratio,
                    "mime_type": "image/png",
                },
            )
            image = result.output_image
            if not image or not image.data:
                raise ValueError("No image returned")
            filename = f"{index:02d}.png"
            (output / filename).write_bytes(base64.b64decode(image.data))
            scene["file"] = filename
        except Exception as exc:
            failed += 1
            print(f"::warning::Scene {index} failed ({type(exc).__name__}).")
            if getattr(exc, "code", None) in (401, 403, 404, 429):
                failed += len(scenes) - index
                break

    (output / "scene-guide.json").write_text(
        json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Generated {count - failed} of {count} requested images.")
    return 1 if count - failed < 12 else 0


if __name__ == "__main__":
    sys.exit(main())
