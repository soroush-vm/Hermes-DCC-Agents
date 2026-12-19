import logging

logger = logging.getLogger("platform.audit")


async def record_event(event: str, ctx, **fields) -> None:
    logger.info("audit_event=%s user_id=%s fields=%s", event, getattr(ctx, "user_id", None), fields)
