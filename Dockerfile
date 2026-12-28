FROM python:3.12.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.lock /app/
# Pillow 13.0.0 has no fixed wheel yet for CVE-2026-137940. Remove the
# unused native ImageMath extension and wrapper in this same image layer.
# Remove this workaround and the paired CI check on the 13.1.0 upgrade.
RUN pip install --no-cache-dir --no-compile --require-hashes -r requirements.lock \
    && pil_dir="$(python -c 'import PIL, pathlib; print(pathlib.Path(PIL.__file__).parent)')" \
    && rm "$pil_dir"/_imagingmath.*.so "$pil_dir"/ImageMath.py

COPY . /app/
ARG VCS_REF=unknown
LABEL org.opencontainers.image.revision=$VCS_REF
RUN DJANGO_DEBUG=true MIKROTIK_ENABLED=false python manage.py collectstatic --noinput

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000"]

