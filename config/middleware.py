"""One change to Django's session handling, for when the database is down."""

from django.contrib.sessions.middleware import SessionMiddleware


class OutageFriendlySessionMiddleware(SessionMiddleware):
    """Django's session middleware, minus a second wait for a database that is down.

    Sessions are stored in PostgreSQL. When it doesn't answer, the page fails, and Django then reads the
    session again to renew the cookie on the error page. That is another connection attempt, so the person
    waits twice as long. Django never saves a session after a 500, so there is nothing to do here.
    """

    def process_response(self, request, response):
        if response.status_code == 500:
            return response
        return super().process_response(request, response)
