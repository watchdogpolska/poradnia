import logging
from http import HTTPStatus
from urllib.parse import urlsplit

from allauth.core import ratelimit
from allauth.idp.oidc.models import Client, Token
from allauth.idp.oidc.views import AuthorizationView as BaseAuthorizationView
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core import signing
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Max, Min, Q
from django.http import (
    FileResponse,
    HttpResponse,
    HttpResponseRedirect,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import TemplateView

from poradnia.mcp import files, protocol, scopes
from poradnia.mcp.access import get_resource_url, is_account_supported

logger = logging.getLogger(__name__)


class ProtectedResourceMetadataView(View):
    """RFC 9728: tells a client which server issues tokens for the endpoint."""

    def get(self, request, *args, **kwargs):
        response = JsonResponse(
            {
                "resource": get_resource_url(request),
                "authorization_servers": [request.build_absolute_uri("/").rstrip("/")],
                "scopes_supported": [scope for scope, _label in scopes.SCOPE_CHOICES],
                "bearer_methods_supported": ["header"],
                "resource_name": "Poradnia",
            }
        )
        response["Access-Control-Allow-Origin"] = "*"
        return response


@method_decorator(never_cache, name="dispatch")
@method_decorator(csrf_exempt, name="dispatch")
class EndpointView(View):
    """
    The MCP endpoint. Only a bearer token counts here: the session cookie is
    ignored, so a page open in the browser cannot act for a signed-in user.
    """

    def dispatch(self, request, *args, **kwargs):
        if not self._is_origin_allowed(request):
            return self._forbidden("Origin not allowed.")
        token = self._get_token(request)
        if token is None:
            return self._challenge(request, HTTPStatus.UNAUTHORIZED)
        request.user = token.user
        request.mcp_token = token
        if request.user.must_change_password:
            return self._forbidden("Change your password on the website first.")
        if not is_account_supported(request.user):
            return self._forbidden("This account cannot be used by applications.")
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        request_id = None
        try:
            if not self._consume_rate("mcp_request"):
                raise protocol.RPCError(
                    protocol.RATE_LIMITED,
                    "Too many requests",
                    status=HTTPStatus.TOO_MANY_REQUESTS,
                )
            message = protocol.parse_message(protocol.read_body(request))
            if "id" not in message:
                return HttpResponse(status=HTTPStatus.ACCEPTED)
            request_id = message["id"]
            result = protocol.handle(
                request, message, request.mcp_token.get_scopes(), self._consume_rate
            )
        except protocol.InsufficientScope as error:
            granted = request.mcp_token.get_scopes()
            return self._challenge(
                request,
                HTTPStatus.FORBIDDEN,
                error="insufficient_scope",
                scope=" ".join([*granted, error.scope]),
            )
        except protocol.RPCError as error:
            return self._error(request_id, error)
        except Exception:
            logger.exception("MCP request failed")
            return self._error(
                request_id,
                protocol.RPCError(
                    protocol.INTERNAL_ERROR,
                    "Internal error",
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                ),
            )
        return JsonResponse({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _is_origin_allowed(self, request):
        origin = request.headers.get("Origin")
        if origin is None:
            return True
        allowed = {f"https://{host}" for host in settings.MCP_CLIENT_HOSTS}
        return origin in allowed or origin == f"{request.scheme}://{request.get_host()}"

    def _get_token(self, request):
        kind, _separator, value = request.headers.get("Authorization", "").partition(
            " "
        )
        if kind.lower() != "bearer" or not value.strip():
            return None
        token = Token.objects.lookup(Token.Type.ACCESS_TOKEN, value.strip())
        # is_valid() covers expiry, a blocked account and a changed password.
        if token is None or token.user is None or not token.is_valid():
            return None
        # allauth accepts a token issued without a resource everywhere. Here the
        # token has to name this endpoint.
        if get_resource_url(request) not in token.get_resources():
            return None
        return token

    def _consume_rate(self, action):
        return ratelimit.consume(
            self.request, action=action, key=str(self.request.user.pk)
        )

    def _challenge(self, request, status, error=None, scope=None):
        if error is None and "Authorization" in request.headers:
            error = "invalid_token"
        metadata_url = request.build_absolute_uri(reverse("mcp:resource_metadata"))
        parts = [f'error="{error}"'] if error else []
        parts.append(f'resource_metadata="{metadata_url}"')
        scope = scope or " ".join(name for name, _label in scopes.SCOPE_CHOICES)
        parts.append(f'scope="{scope}"')
        response = JsonResponse({"error": error or "unauthorized"}, status=status)
        response["WWW-Authenticate"] = f"Bearer {', '.join(parts)}"
        return response

    def _forbidden(self, message):
        error = protocol.RPCError(
            protocol.INVALID_REQUEST, message, status=HTTPStatus.FORBIDDEN
        )
        return self._error(None, error)

    def _error(self, request_id, error):
        body = {"code": error.code, "message": error.message}
        if error.data is not None:
            body["data"] = error.data
        payload = {"jsonrpc": "2.0", "error": body}
        if request_id is not None:
            payload["id"] = request_id
        return JsonResponse(payload, status=error.status)


def _is_link_owner_active(user):
    return (
        user.is_active and not user.must_change_password and is_account_supported(user)
    )


@method_decorator(never_cache, name="dispatch")
@method_decorator(csrf_exempt, name="dispatch")
class UploadView(View):
    """Takes one file for a link made by the create_upload_link tool."""

    http_method_names = ["put"]

    def put(self, request, token, *args, **kwargs):
        try:
            upload = files.find_upload(token)
        except (signing.BadSignature, ObjectDoesNotExist):
            return self._error("The link is not valid.", HTTPStatus.NOT_FOUND)
        if not _is_link_owner_active(upload.user):
            return self._error("The link is not valid.", HTTPStatus.NOT_FOUND)
        if upload.file or upload.letter_id:
            return self._error("The link was already used.", HTTPStatus.CONFLICT)
        try:
            size = files.store_upload(upload, request)
        except files.FileTooLargeError:
            return self._error(
                "The file is larger than 50 MB.", HTTPStatus.REQUEST_ENTITY_TOO_LARGE
            )
        except files.EmptyFileError:
            return self._error("The file is empty.", HTTPStatus.BAD_REQUEST)
        return JsonResponse({"upload_id": upload.pk, "size": size})

    def _error(self, message, status):
        return JsonResponse({"error": message}, status=status)


@method_decorator(never_cache, name="dispatch")
class DownloadView(View):
    """Serves the original file for a link made by get_attachment_link."""

    def get(self, request, token, *args, **kwargs):
        try:
            user_pk, attachment_pk = files.load_download(token)
            user = get_user_model().objects.get(pk=user_pk)
            # Checked again: the access may have been taken away in the meantime.
            if not _is_link_owner_active(user):
                raise ObjectDoesNotExist
            attachment = files.find_attachment(user, attachment_pk)
            content = attachment.attachment.open("rb")
        except (signing.BadSignature, ObjectDoesNotExist, FileNotFoundError):
            return HttpResponse(status=HTTPStatus.NOT_FOUND)
        return FileResponse(content, as_attachment=True, filename=attachment.filename)


class AuthorizationView(BaseAuthorizationView):
    """The consent page, closed to accounts that the endpoint would refuse."""

    def dispatch(self, request, *args, **kwargs):
        user = request.user
        if user.is_authenticated and not is_account_supported(user):
            return render(
                request, "mcp/not_available.html", status=HTTPStatus.FORBIDDEN
            )
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # A decision about access should not wait behind another window.
        context["hide_donate_popup"] = True
        # The name is whatever the application calls itself, the address is not.
        context["client_host"] = urlsplit(context["client"].pk).hostname
        return context


class ConnectedAppsView(LoginRequiredMixin, TemplateView):
    template_name = "mcp/connected_apps.html"

    def get_clients(self):
        own = Q(token__user=self.request.user)
        return (
            Client.objects.filter(own)
            .annotate(
                connected_on=Min("token__created_at", filter=own),
                last_token_on=Max("token__created_at", filter=own),
            )
            .order_by("name", "pk")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["clients"] = self.get_clients()
        context["endpoint_url"] = get_resource_url(self.request)
        return context

    def post(self, request, *args, **kwargs):
        client = get_object_or_404(
            Client.objects.filter(token__user=request.user).distinct(),
            pk=request.POST.get("client"),
        )
        Token.objects.filter(user=request.user, client=client).delete()
        messages.success(
            request, _("%(name)s no longer has access.") % {"name": client.name}
        )
        return HttpResponseRedirect(reverse("mcp:connected_apps"))
