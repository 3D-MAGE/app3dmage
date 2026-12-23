import datetime
from io import BytesIO
from pathlib import Path
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db.models import Min, Max
from django.db.models.functions import ExtractYear
from django.utils import timezone


def year_datetime_range(year: int):
    """Return timezone-aware [start, end) datetimes for the given year in current TZ."""
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.datetime(year, 1, 1, 0, 0, 0), tz)
    end = timezone.make_aware(datetime.datetime(year + 1, 1, 1, 0, 0, 0), tz)
    return start, end


def year_date_range(year: int):
    """Return [start, end) dates for the given year."""
    return datetime.date(year, 1, 1), datetime.date(year + 1, 1, 1)


def get_distinct_years_for_datetime(qs, field_name: str):
    """Return descending list of distinct local years present in a DateTimeField without CONVERT_TZ()."""
    rows = (
        qs.exclude(**{f'{field_name}__isnull': True})
        .annotate(_utc_year=ExtractYear(field_name, tzinfo=datetime.timezone.utc))
        .values('_utc_year')
        .annotate(min_val=Min(field_name), max_val=Max(field_name))
        .order_by()
    )
    years = set()
    for row in rows:
        for bound in (row.get('min_val'), row.get('max_val')):
            if bound is None:
                continue
            if timezone.is_aware(bound):
                bound = timezone.localtime(bound)
            years.add(bound.year)
    return sorted(years, reverse=True)


def get_distinct_years_for_date(qs, field_name: str):
    """Return descending list of distinct years actually present in a DateField."""
    years = (
        qs.exclude(**{f'{field_name}__isnull': True})
        .annotate(_distinct_year=ExtractYear(field_name))
        .values_list('_distinct_year', flat=True)
        .distinct()
        .order_by('-_distinct_year')
    )
    return [int(y) for y in years if y is not None]


def build_querystring(get_params, exclude=(), overrides=None) -> str:
    """Safely rebuild a URL querystring excluding specified keys and applying overrides."""
    params = get_params.copy()
    for key in exclude:
        params.pop(key, None)
    if overrides:
        for key, value in overrides.items():
            if value is None:
                params.pop(key, None)
            else:
                params[key] = str(value)
    return params.urlencode()


def invalidate_navbar_badges_cache():
    """Clear cached counts for navbar notifications and quick notes."""
    cache.delete('navbar_unread_notifications_count')
    cache.delete('navbar_active_notes_count')


def optimize_preview_image(image_field, max_size=(1000, 1000), quality=82):
    """Resize and compress an uploaded ImageField in place before persisting to disk."""
    if not image_field:
        return
    try:
        from PIL import Image, ImageOps

        image_field.open()
        img = Image.open(image_field)
        img = ImageOps.exif_transpose(img)

        orig_name = Path(image_field.name).name
        stem = Path(orig_name).stem
        ext = Path(orig_name).suffix.lower()

        needs_resize = img.width > max_size[0] or img.height > max_size[1]
        if needs_resize:
            img.thumbnail(max_size, Image.Resampling.LANCZOS)

        buf = BytesIO()
        has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)
        if has_alpha:
            if img.mode != 'RGBA':
                img = img.convert('RGBA')
            img.save(buf, format='PNG', optimize=True)
            new_name = f"{stem}.png"
        else:
            if img.mode != 'RGB':
                img = img.convert('RGB')
            img.save(buf, format='JPEG', quality=quality, optimize=True)
            new_name = f"{stem}.jpg" if ext not in ('.jpg', '.jpeg') else orig_name

        buf.seek(0)
        image_field.save(new_name, ContentFile(buf.read()), save=False)
    except Exception:
        # Fallback cleanly if file is not a valid raster image
        pass
