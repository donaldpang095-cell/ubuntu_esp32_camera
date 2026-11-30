import os
from django import template

register = template.Library()

@register.filter
def dict_lookup(dict_obj, key):
    """模板过滤器：从字典中按键取值"""
    if dict_obj is None:
        return None
    try:
        return dict_obj[int(key) if key.isdigit() else key]
    except (KeyError, ValueError, TypeError, AttributeError):
        return None

@register.filter
def image_filename(path):
    """Extract the filename from an absolute image path."""
    if not path:
        return ''
    return os.path.basename(str(path))


@register.filter
def duration(event):
    """模板过滤器：计算时间差"""
    if not event or not hasattr(event, 'ended_at') or not event.ended_at or not event.started_at:
        return '-'
    delta = event.ended_at - event.started_at
    seconds = int(delta.total_seconds())
    
    if seconds < 60:
        return f"{seconds}s"
    elif seconds < 3600:
        return f"{seconds // 60}m {seconds % 60}s"
    else:
        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        return f"{hours}h {minutes}m"
