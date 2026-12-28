"""Turns a refused or failed save into something a page can show."""

import logging
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.http import Http404

from .. import services

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Refusal:
    """Why nothing was saved, and the HTTP status that says so."""

    status: int
    message: str
    conflict: bool = False
    field: str | None = None


INCOMPLETE_FORM = Refusal(400, "The form was incomplete. Reload and try again.")


def attempt(save):
    """Run a save. Returns (result, None) if it worked or (None, refusal) if it didn't.

    A person who may not touch the shipment gets the same 404 as for one that doesn't exist.
    """
    try:
        return save(), None
    except services.AccessDenied:
        raise Http404 from None
    except services.VersionConflict as exc:
        return None, Refusal(409, str(exc), conflict=True)
    except services.SaveError as exc:
        return None, Refusal(400, str(exc), field=exc.field)
    except ValidationError as exc:
        return None, Refusal(400, " ".join(exc.messages))
    except DatabaseError:
        # The transaction rolled back, so nothing was saved. Say so plainly (FR18).
        logger.exception("A save failed")
        return None, Refusal(
            503,
            "The update wasn't saved because of a database problem. Nothing changed, so it's safe to try again.",
        )
