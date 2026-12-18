from django.urls import path

from identity.views import (
    ProfileView,
    SessionRefreshView,
    SessionRevokeView,
    SigninView,
    SignupView,
)

app_name = "identity"

urlpatterns = [
    path("signup", SignupView.as_view(), name="signup"),
    path("signin", SigninView.as_view(), name="signin"),
    path("session/refresh", SessionRefreshView.as_view(), name="session-refresh"),
    path("session/revoke", SessionRevokeView.as_view(), name="session-revoke"),
    path("profile", ProfileView.as_view(), name="profile"),
]
