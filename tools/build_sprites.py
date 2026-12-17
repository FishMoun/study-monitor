"""把 Tiny Kitten Game Sprite（CC0）的逐帧 PNG 裁剪、缩放并拼成横向精灵表。

用法：
    python tools/build_sprites.py <解压后的素材目录> [输出目录]

素材来源：https://opengameart.org/content/tiny-kitten-game-sprite
作者 Segel，CC0 1.0。解压后的目录里应包含 01_Idle、02_Run、03_Jump、04_Hurt、05_Dead。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

TARGET_H = 256   # 站立姿态的目标高度（像素）；所有动作共用同一缩放比例，保证大小一致
FPS = {"idle": 8, "run": 12, "jump_up": 10, "jump_fall": 10, "hurt": 10, "lie": 2}

# 动作名 -> (素材子目录, 取哪几帧；None 表示全部)
GROUPS = {
    "idle": ("01_Idle", None),
    "run": ("02_Run", None),
    "jump_up": ("03_Jump/01_Up", None),
    "jump_fall": ("03_Jump/02_Fall", None),
    "hurt": ("04_Hurt", None),
    "lie": ("05_Dead", (6, 8)),   # 只取最后两帧（已经躺下），用作打盹姿势
}


def union_box(images: list[Image.Image]) -> tuple[int, int, int, int]:
    boxes = [im.getbbox() for im in images]
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        raise ValueError("这组帧全是透明的")
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    src = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("assistant/assets/sprites")
    out.mkdir(parents=True, exist_ok=True)

    groups: dict[str, list[Path]] = {}
    for name, (sub, _) in GROUPS.items():
        files = sorted((src / sub).glob('*.png'))
        if not files:
            raise SystemExit(f"找不到帧：{src / sub}")
        groups[name] = files

    # 缩放比例按待机动作的并集高度定，其余动作沿用
    idle_imgs = [Image.open(p).convert("RGBA") for p in groups["idle"]]
    box = union_box(idle_imgs)
    scale = TARGET_H / (box[3] - box[1])

    meta: dict[str, dict] = {}
    for name, (_, pick) in GROUPS.items():
        files = groups[name]
        if pick is not None:
            lo, hi = pick
            files = files[lo:hi] if len(files) >= hi else files[-2:]
        imgs = [Image.open(p).convert("RGBA") for p in files]
        box = union_box(imgs)
        w = max(1, round((box[2] - box[0]) * scale))
        h = max(1, round((box[3] - box[1]) * scale))
        sheet = Image.new('RGBA', (w * len(imgs), h), (0, 0, 0, 0))
        for i, im in enumerate(imgs):
            frame = im.crop(box).resize((w, h), Image.LANCZOS)
            sheet.alpha_composite(frame, (i * w, 0))
        sheet.save(out / f"{name}.png", optimize=True)
        meta[name] = {"file": f"{name}.png", "frames": len(imgs), "w": w, "h": h, "fps": FPS[name]}
        print(f"{name}: {len(imgs)} 帧 {w}x{h} -> {out / (name + '.png')}")

    # 托盘与窗口图标：待机第一帧，居中放在正方形透明底上
    first = Image.open(groups["idle"][0]).convert("RGBA")
    b = first.getbbox()
    crop = first.crop(b)
    side = max(crop.size) + 16
    icon = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    icon.alpha_composite(crop, ((side - crop.width) // 2, (side - crop.height) // 2))
    icon = icon.resize((128, 128), Image.LANCZOS)
    icon.save(out / "icon.png", optimize=True)

    (out / "sprites.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("sprites.json", json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
