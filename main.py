import logging
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth
from pydantic import BaseModel, ConfigDict, Field

from firebase_client import firebase_app
from services.dispatch import dispatch
from services.routing import RoutingError

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
bearer = HTTPBearer(auto_error=False)


class DispatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bookingId: str = Field(pattern=r"^[a-zA-Z0-9]{20}$")


@app.exception_handler(RequestValidationError)
async def malformed_request(_request: Request, _exc: RequestValidationError):
    return JSONResponse({"detail": "INVALID_BOOKING_REQUEST"}, status_code=422)


@app.get("/health")
def health():
    return {"status": "ok", "service": "ambugo-backend"}


@app.post("/dispatch")
def request_dispatch(body: DispatchRequest,
                     credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if credentials is None:
        raise HTTPException(401, "AUTH_REQUIRED")
    try:
        admin = firebase_app()
        try:
            token = auth.verify_id_token(credentials.credentials, app=admin)
        except (auth.InvalidIdTokenError, ValueError):
            raise HTTPException(401, "INVALID_TOKEN") from None
        return dispatch(token["uid"], body.bookingId)
    except HTTPException:
        raise
    except RoutingError as exc:
        reason = str(exc)
        code = {"ROUTING_QUOTA": 429, "ROUTING_TIMEOUT": 504}.get(reason, 503)
        raise HTTPException(code, reason) from None
    except Exception as exc:
        # Provider exception text can contain URLs, credential data or request headers.
        logging.error("Dispatch unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "DISPATCH_UNAVAILABLE") from None
