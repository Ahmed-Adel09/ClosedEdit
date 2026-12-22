"""Motion graphics skill: legacy beat templates plus HyperFrames/Canva component library."""
from open_edit.agent.skills.motion_graphics.engine import (
    MotionTemplateParams,
    generate_visual,
)
from open_edit.agent.skills.motion_graphics.library import (
    TemplateSpec,
    get_template_spec,
    list_templates,
    render_template_html,
    write_template_html,
)
from open_edit.agent.skills.motion_graphics.tokens import (
    ASPECT_RATIO_DIMENSIONS,
    SAFE_MARGINS,
    BrandTokens,
    SafeMargins,
    canvas_dimensions,
    resolve_brand_tokens,
    safe_margins,
)

__all__ = [
    "ASPECT_RATIO_DIMENSIONS",
    "SAFE_MARGINS",
    "BrandTokens",
    "MotionTemplateParams",
    "SafeMargins",
    "TemplateSpec",
    "canvas_dimensions",
    "generate_visual",
    "get_template_spec",
    "list_templates",
    "render_template_html",
    "resolve_brand_tokens",
    "safe_margins",
    "write_template_html",
]
