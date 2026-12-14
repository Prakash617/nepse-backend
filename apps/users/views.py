"""User authentication API."""

import logging

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.authentication import BasicAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.users.authentication import CsrfExemptSessionAuthentication

User = get_user_model()
logger = logging.getLogger(__name__)


@api_view(["POST"])
@authentication_classes([CsrfExemptSessionAuthentication, BasicAuthentication])
@permission_classes([AllowAny])
def register_view(request: Request) -> Response:
    """Register a new user."""
    username = request.data.get("username", "").strip()
    email = request.data.get("email", "").strip()
    password = request.data.get("password", "")
    password2 = request.data.get("password2", "")

    if not username or not password:
        return Response(
            {"error": "Username and password are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if password != password2:
        return Response(
            {"error": "Passwords do not match."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if User.objects.filter(username=username).exists():
        return Response(
            {"error": "Username already exists."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        validate_password(password)
    except ValidationError as e:
        return Response(
            {"error": " ".join(e.messages)},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user = User.objects.create_user(
        username=username, email=email, password=password
    )
    login(request, user)
    return Response(
        {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "session_key": request.session.session_key,
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@authentication_classes([CsrfExemptSessionAuthentication, BasicAuthentication])
@permission_classes([AllowAny])
def login_view(request: Request) -> Response:
    """Log in a user."""
    username = request.data.get("username", "")
    password = request.data.get("password", "")

    user = authenticate(request, username=username, password=password)
    if user is None:
        return Response(
            {"error": "Invalid credentials."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    login(request, user)
    return Response(
        {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "session_key": request.session.session_key,
        }
    )


@api_view(["POST", "GET"])
@authentication_classes([CsrfExemptSessionAuthentication, BasicAuthentication])
@permission_classes([AllowAny])
def logout_view(request: Request) -> Response:
    """Log out the current user."""
    logout(request)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me_view(request: Request) -> Response:
    """Get the current user's profile."""
    user = request.user
    return Response(
        {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "session_key": request.session.session_key,
        }
    )

@api_view(["POST"])
@authentication_classes([CsrfExemptSessionAuthentication, BasicAuthentication])
@permission_classes([AllowAny])
def google_login_view(request: Request) -> Response:
    """Verify a Google ID token and log in (or register) the user."""
    import re

    from django.conf import settings
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    credential = request.data.get("credential", "").strip()
    if not credential:
        return Response(
            {"error": "Google credential token is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    client_id = getattr(settings, "GOOGLE_CLIENT_ID", "")
    if not client_id:
        return Response(
            {"error": "Google login is not configured on the server."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    try:
        idinfo = id_token.verify_oauth2_token(
            credential, google_requests.Request(), client_id
        )
    except ValueError as exc:
        logger.warning("Google token verification failed: %s", exc)
        return Response(
            {"error": "Invalid Google token."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    email = (idinfo.get("email") or "").strip().lower()
    if not email or not idinfo.get("email_verified", False):
        return Response(
            {"error": "Google account email is not verified."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        base_username = re.sub(r"[^a-zA-Z0-9_.-]", "", email.split("@")[0])[:120] or "user"
        username = base_username
        suffix = 1
        while User.objects.filter(username=username).exists():
            username = f"{base_username}_{suffix}"
            suffix += 1
        user = User.objects.create_user(
            username=username,
            email=email,
            first_name=idinfo.get("given_name", "")[:150],
            last_name=idinfo.get("family_name", "")[:150],
        )
        user.set_unusable_password()
        user.save(update_fields=["password"])

    if not user.is_active:
        return Response(
            {"error": "User account is disabled."},
            status=status.HTTP_403_FORBIDDEN,
        )

    login(request, user)
    return Response(
        {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "session_key": request.session.session_key,
        }
    )
