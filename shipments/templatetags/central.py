"""The template filter that shows a time in Central Time with CST or CDT."""

from django import template

from .. import central_time

register = template.Library()


@register.filter
def central(instant, layout="M j, Y, g:i A"):
    """A date and time in Central Time with CDT or CST after it."""
    return central_time.describe(instant, layout) if instant else ""
