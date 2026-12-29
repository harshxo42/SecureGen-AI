from app.db.models import Product

# Proprietary server-side prompt template; never serialized to frontend clients.
_SERVER_PROMPT_VERSION = "v1-server-protected"
_SERVER_STORYBOARD_TEMPLATE = (
    "[PROPRIETARY_TEMPLATE:{version}] Hook: Open on '{title}' solving a real pain point for "
    "{audience} in the {category} space. Scene 2: Highlight key benefit derived from product brief. "
    "CTA: Invite viewers to try '{title}' today."
)


def build_synthetic_ad_output(product: Product | None, job_id: str) -> tuple[str, str, str]:
    """Generate synthetic ad storyboard summary and output URL exclusively on the server."""
    if product is not None:
        summary = _SERVER_STORYBOARD_TEMPLATE.format(
            version=_SERVER_PROMPT_VERSION,
            title=product.title,
            audience=product.target_audience,
            category=product.category,
        )
    else:
        summary = (
            f"[PROPRIETARY_TEMPLATE:{_SERVER_PROMPT_VERSION}] Synthetic 30s product showcase ad "
            f"generated for job {job_id}."
        )

    # Return only sanitized customer-facing script preview, keeping internal template markers stripped.
    public_summary = summary.replace(f"[PROPRIETARY_TEMPLATE:{_SERVER_PROMPT_VERSION}] ", "")
    output_url = f"/api/jobs/{job_id}/artifact"
    return _SERVER_PROMPT_VERSION, public_summary, output_url
