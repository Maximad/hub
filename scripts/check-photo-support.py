"""Verify the Pillow 13.0.0 release image mitigation and catalog operations.

https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9
Remove the paired Dockerfile and pip-audit exceptions on upgrade.
"""
from importlib.metadata import version
from importlib.util import find_spec
from io import BytesIO

from PIL import Image, ImageOps


def check_photo_support():
    if version('Pillow') != '13.0.0':
        raise RuntimeError('Remove the temporary Pillow mitigation and audit exception on upgrade.')
    if find_spec('PIL._imagingmath') is not None or find_spec('PIL.ImageMath') is not None:
        raise RuntimeError('ImageMath present in release')
    for fmt in ('JPEG', 'PNG', 'GIF', 'WEBP'):
        original = BytesIO()
        Image.new('RGB', (16, 8), '#253432').save(original, fmt)
        original.seek(0)
        with Image.open(original) as image:
            image.verify()
        original.seek(0)
        with Image.open(original) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail((8, 8), Image.Resampling.LANCZOS)
            thumbnail = BytesIO()
            image.convert('RGB').save(thumbnail, format='WEBP', quality=80, method=6)
        thumbnail.seek(0)
        with Image.open(thumbnail) as result:
            result.load()
            if result.size != (8, 4):
                raise RuntimeError('Incorrect thumbnail size')
        print(fmt, 'to WebP passed')


if __name__ == '__main__':
    check_photo_support()
