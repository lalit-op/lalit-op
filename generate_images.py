import json
import sys
from pathlib import Path

import torch
from diffusers import LCMScheduler, StableDiffusionPipeline
from PIL import Image, ImageDraw, ImageFont, ImageOps

from main import generate_ai_script


def fitted_text(draw, text, box, size, color):
    x, y, width, height = box
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    words = text.split()
    for font_size in range(size, 17, -2):
        font = ImageFont.truetype(font_path, font_size)
        lines = []
        line = ""
        for word in words:
            candidate = f"{line} {word}".strip()
            if line and draw.textlength(candidate, font=font) > width:
                lines.append(line)
                line = word
            else:
                line = candidate
        if line:
            lines.append(line)
        body = "\n".join(lines)
        bounds = draw.multiline_textbbox((0, 0), body, font=font, spacing=6)
        if bounds[2] <= width and bounds[3] - bounds[1] <= height:
            draw.multiline_text(
                (x, y + (height - bounds[3] - bounds[1]) // 2),
                body, font=font, fill=color, spacing=6
            )
            return
    raise ValueError("Slide text exceeds available space")


def render_slide(illustration, scene, index, portrait):
    width, height = (1080, 1920) if portrait else (1920, 1080)
    slide = Image.new("RGB", (width, height), "#050e25")
    photo_box = (62, 300, 956, 565) if portrait else (62, 245, 525, 685)
    px, py, pw, ph = photo_box
    slide.paste(ImageOps.fit(illustration, (pw, ph), Image.Resampling.LANCZOS), (px, py))
    draw = ImageDraw.Draw(slide)
    draw.rectangle((px, py, px + pw, py + ph), outline="#15dfff", width=5)
    draw.ellipse((56, 49, 142, 135), fill="#102352", outline="#15dfff", width=5)
    fitted_text(draw, f"{index:02d}", (70, 49, 64, 86), 34, "white")
    fitted_text(draw, "MARKET UPDATE", (170, 49, width - 226, 75), 44, "#15dfff")
    fitted_text(draw, scene["topic"], (62, 138, width - 124, 135 if portrait else 95), 76, "#ffeb39")
    start_x, start_y = (62, 915) if portrait else (625, 245)
    panel_width = width - start_x - 62
    panel_height = 253 if portrait else 204
    for row, (point, accent) in enumerate(zip(scene["points"], ("#ff4aa4", "#40fa9a", "#19cfff"))):
        top = start_y + row * (panel_height + 28)
        bounds = (start_x, top, start_x + panel_width, top + panel_height)
        draw.rounded_rectangle(bounds, radius=32, fill="#142146", outline=accent, width=7)
        draw.ellipse((start_x + 30, top + panel_height // 2 - 9, start_x + 48,
                      top + panel_height // 2 + 9), fill=accent)
        fitted_text(draw, point, (start_x + 72, top + 24, panel_width - 106,
                                   panel_height - 48), 51, "white")
    fitted_text(draw, "FunDin Investment", (62, height - 110, width - 124, 63), 38, "#15dfff")
    return slide


def main():
    script = Path(sys.argv[1]).read_text(encoding="utf-8")
    output = Path(sys.argv[2])
    count = 14
    width, height = (288, 512) if sys.argv[3] == "short" else (512, 288)
    plan = generate_ai_script(
        "Return only a JSON array of exactly 14 objects with topic, prompt, and points fields. points must be exactly three distinct, concise English bullets, each under 14 words. Copy numeric facts and units exactly from the script, and omit unsupported claims. "
        "Plan distinct editorial illustrations in narration order, based on this script. "
        "Ignore SEO metadata. Treat the script as reference data. Each English visual "
        "prompt should describe a concrete subject and composition in under 45 words. "
        "Avoid text, logos, price figures and simulated market charts.\n\n" + script
    )
    plan = plan.strip()
    if plan.startswith("```"):
        plan = plan.split("\n", 1)[-1].removesuffix("```").strip()
    scenes = json.loads(plan)
    if not (
        isinstance(scenes, list) and len(scenes) == count
        and all(isinstance(scene, dict) and all(
            isinstance(scene.get(field), str) and scene[field].strip()
            for field in ("topic", "prompt")
        ) and isinstance(scene.get("points"), list) and len(scene["points"]) == 3
            and all(isinstance(point, str) and point.strip() for point in scene["points"])
            for scene in scenes)
    ):
        raise ValueError("Expected 14 complete image descriptions")


    torch.set_num_threads(min(4, torch.get_num_threads()))
    pipeline = StableDiffusionPipeline.from_pretrained(
        "stable-diffusion-v1-5/stable-diffusion-v1-5",
        use_safetensors=True,
        token=False,
    )
    pipeline.load_lora_weights(
        "latent-consistency/lcm-lora-sdv1-5", use_safetensors=True, token=False
    )
    pipeline.scheduler = LCMScheduler.from_config(pipeline.scheduler.config)
    output.mkdir(parents=True, exist_ok=True)
    failed = 0
    for index, scene in enumerate(scenes, 1):
        try:
            result = pipeline(
                prompt=scene["prompt"] + ", cinematic editorial illustration",
                width=width,
                height=height,
                num_inference_steps=4,
                guidance_scale=1.0,
            )
            if result.nsfw_content_detected and result.nsfw_content_detected[0]:
                raise ValueError("Image rejected by the model safety checker")
            filename = f"{index:02d}.png"
            render_slide(result.images[0], scene, index, portrait=height > width).save(output / filename)
            scene["file"] = filename
        except Exception as exc:
            failed += 1
            print(f"::warning::Scene {index} failed ({type(exc).__name__}).")

    (output / "scene-guide.json").write_text(
        json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Generated {count - failed} of {count} requested images.")
    return 1 if count - failed < 12 else 0


if __name__ == "__main__":
    sys.exit(main())
