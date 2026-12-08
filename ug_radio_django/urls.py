"""
URL configuration for ug_radio_django project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.urls import path
from myapp.views import (
    HomeView,
    AccountView,
    LoginView,
    SongView,
    LibraryView,
    PlaylistsView,
    PlaylistDetailView,
    MeView,
    TokenRedeemView,
    TokenRefreshView,
    PasswordResetRequestView,
    PasswordResetConfirmView,
    SetPasswordView,
)

urlpatterns = [
    path('ground/', HomeView.as_view()),
    path('musicv2/', AccountView.as_view()),
    path('musicv2/redeem/', TokenRedeemView.as_view()),
    path('login/', LoginView.as_view()),
    path('songs/', SongView.as_view()),
    path('add/', LibraryView.as_view()),
    path('playlists/', PlaylistsView.as_view()),
    path('playlists/<int:pk>/', PlaylistDetailView.as_view()),
    path('me/', MeView.as_view()),
    path('token/refresh/', TokenRefreshView.as_view()),
    path('password-reset/', PasswordResetRequestView.as_view()),
    path('password-reset/confirm/', PasswordResetConfirmView.as_view()),
    path('set-password/', SetPasswordView.as_view()),
]
