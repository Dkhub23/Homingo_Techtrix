"""Safe Markdown rendering for assistant messages."""

import bleach
import markdown
from markupsafe import Markup


ALLOWED_TAGS = {
    "a", "blockquote", "br", "code", "del", "em", "h1", "h2", "h3", "h4",
    "h5", "h6", "hr", "i", "li", "ol", "p", "pre", "strong", "table",
    "tbody", "td", "th", "thead", "tr", "ul",
}


def render_markdown(text):
    """Render Markdown and return HTML with unsafe markup and URLs removed."""
    rendered = markdown.markdown(
        str(text or ""),
        extensions=["fenced_code", "sane_lists", "tables"],
        output_format="html",
    )
    cleaned = bleach.clean(
        rendered,
        tags=ALLOWED_TAGS,
        attributes={"a": ["href", "title"]},
        protocols={"http", "https", "mailto"},
        strip=True,
    )
    return Markup(cleaned)
