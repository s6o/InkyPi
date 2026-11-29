import requests
from PIL import Image, ImageEnhance, ImageOps, ImageFilter
from io import BytesIO
import os
import logging
import hashlib
import tempfile
import subprocess
import shutil

logger = logging.getLogger(__name__)

def get_image(image_url):
    from utils.http_client import get_http_session
    response = get_http_session().get(image_url, timeout=30)
    img = None
    if 200 <= response.status_code < 300 or response.status_code == 304:
        img = Image.open(BytesIO(response.content))
    else:
        logger.error(f"Received non-200 response from {image_url}: status_code: {response.status_code}")
    return img

def change_orientation(image, orientation, inverted=False):
    if orientation == 'horizontal':
        angle = 0
    elif orientation == 'vertical':
        angle = 90

    if inverted:
        angle = (angle + 180) % 360

    if angle == 0:
        return image  # avoid a full-frame copy when no rotation is needed
    return image.rotate(angle, expand=1)

def resize_image(image, desired_size, image_settings=[]):
    img_width, img_height = image.size
    desired_width, desired_height = desired_size
    desired_width, desired_height = int(desired_width), int(desired_height)

    img_ratio = img_width / img_height
    desired_ratio = desired_width / desired_height

    keep_width = "keep-width" in image_settings

    # Already the right size: skip the crop and LANCZOS resample (expensive on a Pi Zero)
    if (img_width, img_height) == (desired_width, desired_height):
        return image

    x_offset, y_offset = 0,0
    new_width, new_height = img_width,img_height
    # Step 1: Determine crop dimensions
    desired_ratio = desired_width / desired_height
    if img_ratio > desired_ratio:
        # Image is wider than desired aspect ratio
        new_width = int(img_height * desired_ratio)
        if not keep_width:
            x_offset = (img_width - new_width) // 2
    else:
        # Image is taller than desired aspect ratio
        new_height = int(img_width / desired_ratio)
        if not keep_width:
            y_offset = (img_height - new_height) // 2

    # Step 2: Crop the image
    image = image.crop((x_offset, y_offset, x_offset + new_width, y_offset + new_height))

    # Step 3: Resize to the exact desired dimensions (if necessary)
    return image.resize((desired_width, desired_height), Image.LANCZOS)

def apply_image_enhancement(img, image_settings={}):
    # Convert image to RGB mode if necessary for enhancement operations
    # ImageEnhance requires RGB mode for operations like blend
    if img.mode not in ('RGB', 'L'):
        img = img.convert('RGB')

    # Each enhance() call blends over the full image, so skip factors of 1.0
    # (the no-op default) to avoid wasted full-frame passes on low-resource devices.
    enhancements = [
        (ImageEnhance.Brightness, image_settings.get("brightness", 1.0)),
        (ImageEnhance.Contrast, image_settings.get("contrast", 1.0)),
        (ImageEnhance.Color, image_settings.get("saturation", 1.0)),
        (ImageEnhance.Sharpness, image_settings.get("sharpness", 1.0)),
    ]
    for enhancer, factor in enhancements:
        if factor != 1.0:
            img = enhancer(img).enhance(factor)

    return img

# PNG compression level used for images saved by InkyPi. Level 1 is several
# times faster than Pillow's default (6) on a Pi Zero and files are only
# slightly bigger.
PNG_COMPRESS_LEVEL = 1

def save_png(image, path):
    """Save an image as PNG using fast compression."""
    image.save(path, format="PNG", compress_level=PNG_COMPRESS_LEVEL)

def compute_image_hash(image):
    """Compute SHA-256 hash of an image."""
    image = image.convert("RGB")
    img_bytes = image.tobytes()
    return hashlib.sha256(img_bytes).hexdigest()

def take_screenshot_html(html_str, dimensions, timeout_ms=None):
    image = None
    try:
        # Create a temporary HTML file
        with tempfile.NamedTemporaryFile(suffix=".html", delete=False) as html_file:
            html_file.write(html_str.encode("utf-8"))
            html_file_path = html_file.name

        image = take_screenshot(html_file_path, dimensions, timeout_ms)

        # Remove html file
        os.remove(html_file_path)

    except Exception as e:
        logger.error(f"Failed to take screenshot: {str(e)}")

    return image

def _find_chromium_binary():
    """Find the first available Chromium-based binary in system PATH."""
    candidates = ["chromium-headless-shell", "chromium", "chrome"]
    for candidate in candidates:
        path = shutil.which(candidate)
        if path:
            logger.debug(f"Found browser binary: {candidate} at {path}")
            return candidate
    return None


def chromium_unsupported_reason():
    """Why Chromium cannot run on this machine, or None if it should work.

    Chromium is only built for ARMv7+ (it needs NEON), so it crashes with an
    illegal instruction on ARMv6 boards such as the Raspberry Pi Zero / Zero W.
    """
    import platform
    if platform.machine().lower().startswith("armv6"):
        return "Chromium does not run on ARMv6 CPUs (Raspberry Pi Zero / Zero W / 1)"
    return None


def take_screenshot(target, dimensions, timeout_ms=None):
    image = None
    reason = chromium_unsupported_reason()
    if reason:
        logger.error(f"Cannot take screenshot: {reason}")
        return None
    try:
        # Find available browser binary
        browser = _find_chromium_binary()
        if not browser:
            logger.error("No Chromium-based browser found. Install chromium, chromium-headless-shell, or chrome.")
            return None

        # Create a temporary output file for the screenshot
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as img_file:
            img_file_path = img_file.name

        command = [
            browser,
            target,
            "--headless",
            f"--screenshot={img_file_path}",
            f"--window-size={dimensions[0]},{dimensions[1]}",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--use-gl=swiftshader",
            "--hide-scrollbars",
            "--in-process-gpu",
            "--js-flags=--jitless",
            "--disable-zero-copy",
            "--disable-gpu-memory-buffer-compositor-resources",
            "--disable-extensions",
            "--disable-plugins",
            "--mute-audio",
            "--renderer-process-limit=1",
            "--no-zygote",
            "--no-sandbox"
        ]
        if timeout_ms:
            command.append(f"--timeout={timeout_ms}")
        result = subprocess.run(command, capture_output=True, check=False)

        # Check if the process failed or the output file is missing
        if result.returncode != 0 or not os.path.exists(img_file_path):
            if result.returncode in (-4, 132):  # SIGILL
                logger.error("Failed to take screenshot: Chromium crashed with an illegal instruction, "
                             "this CPU is not supported by Chromium")
            logger.error(f"Failed to take screenshot (return code: {result.returncode})")
            return None

        # Load the image using PIL
        with Image.open(img_file_path) as img:
            image = img.copy()

        # Remove image files
        os.remove(img_file_path)

    except Exception as e:
        logger.error(f"Failed to take screenshot: {str(e)}")

    return image

def draft_for_display(img, dimensions):
    """Let the JPEG decoder decode at a reduced scale (1/2 .. 1/8) that still
    covers the display. Much faster on a Pi Zero than decoding a full 12MP
    photo. No-op for other formats or after loading.

    The requested size is swapped for photos whose EXIF orientation rotates
    them by 90 degrees, so the image still covers the display after
    ImageOps.exif_transpose."""
    w, h = int(dimensions[0]), int(dimensions[1])
    try:
        if img.getexif().get(0x0112, 1) in (5, 6, 7, 8):
            w, h = h, w
        img.draft("RGB", (w, h))
    except Exception:
        pass
    return img


def fit_image(img, dimensions, method=Image.LANCZOS):
    """Like ImageOps.fit (center crop to the aspect ratio, then resize) but in a
    single resize call with reducing_gap, which is much faster for large images."""
    w, h = img.size
    tw, th = int(dimensions[0]), int(dimensions[1])
    target_ratio = tw / th
    if w / h > target_ratio:
        crop_w = h * target_ratio
        box = ((w - crop_w) / 2, 0, (w + crop_w) / 2, h)
    else:
        crop_h = w / target_ratio
        box = (0, (h - crop_h) / 2, w, (h + crop_h) / 2)
    return img.resize((tw, th), method, box=box, reducing_gap=2.0)


def contain_image(img, dimensions, method=Image.LANCZOS):
    """Like ImageOps.contain (fit inside dimensions, keep aspect) using reducing_gap."""
    w, h = img.size
    scale = min(dimensions[0] / w, dimensions[1] / h)
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    if size == img.size:
        return img
    return img.resize(size, method, reducing_gap=2.0)


def pad_image_color(img, dimensions, color):
    """Like ImageOps.pad: contain the image and center it on a solid color."""
    img = contain_image(img, dimensions)
    bkg = Image.new(img.mode, tuple(int(d) for d in dimensions), color)
    bkg.paste(img, ((bkg.width - img.width) // 2, (bkg.height - img.height) // 2))
    return bkg


def pad_image_blur(img: Image, dimensions: tuple[int, int]) -> Image:
    img = contain_image(img, dimensions)
    # The background is blurred anyway, so build it from the already shrunk
    # image instead of resizing the full-size original a second time.
    bkg = ImageOps.fit(img, dimensions, method=Image.BILINEAR)
    bkg = bkg.filter(ImageFilter.BoxBlur(8))

    img_size = img.size
    bkg.paste(img, ((dimensions[0] - img_size[0]) // 2, (dimensions[1] - img_size[1]) // 2))
    return bkg
