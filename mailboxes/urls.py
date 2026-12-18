from django.urls import path

from mailboxes.views import (
    MailboxAuthorizeView,
    MailboxCurrentView,
    MailboxOAuthReturnView,
)

app_name = "mailboxes"

urlpatterns = [
    path("authorize", MailboxAuthorizeView.as_view(), name="authorize"),
    path("oauth/return", MailboxOAuthReturnView.as_view(), name="oauth-return"),
    path("current", MailboxCurrentView.as_view(), name="current"),
]
