from datetime import timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.utils import timezone
from rest_framework import generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView

from .models import EmailVerificationToken, PasswordResetToken, User
from .serializers import (
    CustomTokenObtainPairSerializer, RegisterSerializer, UserSerializer,
)

TOKEN_EXPIRY_HOURS = 24


def _send_verification_email(user, token_obj):
    link = f"{settings.FRONTEND_URL}/auth/verify-email?token={token_obj.token}"
    send_mail(
        subject="Vérifiez votre adresse email — Diaspora Ivoirienne",
        message=(
            f"Bonjour {user.first_name},\n\n"
            f"Cliquez sur le lien ci-dessous pour vérifier votre adresse email :\n{link}\n\n"
            f"Ce lien expire dans {TOKEN_EXPIRY_HOURS} heures.\n\n"
            "L'équipe Diaspora Ivoirienne"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=True,
    )


def _send_password_reset_email(user, token_obj):
    link = f"{settings.FRONTEND_URL}/auth/reset-password?token={token_obj.token}"
    send_mail(
        subject="Réinitialisation de mot de passe — Diaspora Ivoirienne",
        message=(
            f"Bonjour {user.first_name},\n\n"
            f"Cliquez sur le lien ci-dessous pour réinitialiser votre mot de passe :\n{link}\n\n"
            f"Ce lien expire dans {TOKEN_EXPIRY_HOURS} heures. Si vous n'avez pas fait cette demande, ignorez cet email.\n\n"
            "L'équipe Diaspora Ivoirienne"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=True,
    )


class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    permission_classes = [permissions.AllowAny]
    serializer_class = RegisterSerializer

    def perform_create(self, serializer):
        user = serializer.save()
        token = EmailVerificationToken.objects.create(user=user)
        _send_verification_email(user, token)


class LoginView(TokenObtainPairView):
    permission_classes = [permissions.AllowAny]
    serializer_class = CustomTokenObtainPairSerializer


class ProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.request.user


class UserListView(generics.ListAPIView):
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]

    ALLOWED_ORDERING = {'trust_score', '-trust_score', 'date_joined', '-date_joined'}

    def get_queryset(self):
        qs = User.objects.filter(is_active=True)
        continent = self.request.query_params.get('continent')
        country = self.request.query_params.get('country')
        ordering = self.request.query_params.get('ordering')
        if continent:
            qs = qs.filter(continent=continent)
        if country:
            qs = qs.filter(country_of_residence__icontains=country)
        if ordering and ordering in self.ALLOWED_ORDERING:
            qs = qs.order_by(ordering)
        return qs


class DashboardStatsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from django.apps import apps
        from apps.notifications.models import Notification

        member_count = User.objects.filter(is_active=True).count()

        Event = apps.get_model('events', 'Event')
        upcoming_events = Event.objects.filter(start_datetime__gte=timezone.now()).count()

        Business = apps.get_model('business', 'Business')
        active_businesses = Business.objects.filter(is_active=True).count()

        unread_notifications = Notification.objects.filter(
            recipient=request.user, is_read=False
        ).count()

        return Response({
            'members': member_count,
            'upcoming_events': upcoming_events,
            'active_businesses': active_businesses,
            'unread_notifications': unread_notifications,
        })


class VerifyEmailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        token_str = request.query_params.get('token')
        if not token_str:
            return Response({'detail': 'Token manquant.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            token = EmailVerificationToken.objects.select_related('user').get(token=token_str)
        except (EmailVerificationToken.DoesNotExist, ValueError):
            return Response({'detail': 'Token invalide.'}, status=status.HTTP_400_BAD_REQUEST)

        if token.is_used:
            return Response({'detail': 'Ce lien a déjà été utilisé.'}, status=status.HTTP_400_BAD_REQUEST)
        if token.created_at < timezone.now() - timedelta(hours=TOKEN_EXPIRY_HOURS):
            return Response({'detail': 'Ce lien a expiré.'}, status=status.HTTP_400_BAD_REQUEST)

        token.is_used = True
        token.save(update_fields=['is_used'])
        token.user.is_verified = True
        token.user.save(update_fields=['is_verified'])
        return Response({'detail': 'Email vérifié avec succès.'})


class ResendVerificationView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        user = request.user
        if user.is_verified:
            return Response({'detail': 'Votre email est déjà vérifié.'})
        token = EmailVerificationToken.objects.create(user=user)
        _send_verification_email(user, token)
        return Response({'detail': 'Email de vérification envoyé.'})


class PasswordResetRequestView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        email = request.data.get('email', '').strip().lower()
        try:
            user = User.objects.get(email=email, is_active=True)
            token = PasswordResetToken.objects.create(user=user)
            _send_password_reset_email(user, token)
        except User.DoesNotExist:
            pass  # Silently succeed to prevent user enumeration
        return Response({'detail': 'Si cet email existe, un lien de réinitialisation a été envoyé.'})


class PasswordResetConfirmView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        token_str = request.data.get('token', '')
        new_password = request.data.get('new_password', '')

        if not token_str or not new_password:
            return Response(
                {'detail': 'Token et nouveau mot de passe requis.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            token = PasswordResetToken.objects.select_related('user').get(token=token_str)
        except (PasswordResetToken.DoesNotExist, ValueError):
            return Response({'detail': 'Token invalide.'}, status=status.HTTP_400_BAD_REQUEST)

        if token.is_used:
            return Response({'detail': 'Ce lien a déjà été utilisé.'}, status=status.HTTP_400_BAD_REQUEST)
        if token.created_at < timezone.now() - timedelta(hours=TOKEN_EXPIRY_HOURS):
            return Response({'detail': 'Ce lien a expiré.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            validate_password(new_password, token.user)
        except DjangoValidationError as e:
            return Response({'detail': list(e.messages)}, status=status.HTTP_400_BAD_REQUEST)

        token.user.set_password(new_password)
        token.user.save(update_fields=['password'])
        token.is_used = True
        token.save(update_fields=['is_used'])
        # Invalidate all other reset tokens for this user
        PasswordResetToken.objects.filter(user=token.user, is_used=False).update(is_used=True)
        return Response({'detail': 'Mot de passe réinitialisé avec succès.'})
