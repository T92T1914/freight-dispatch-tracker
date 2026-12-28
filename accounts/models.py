"""One user table for both roles. Usernames are stored in lowercase, so sign in ignores case."""

from django.contrib.auth.models import AbstractUser, UserManager
from django.core.validators import RegexValidator
from django.db import models

USERNAME_VALIDATOR = RegexValidator(
    r"^[a-z0-9_]{3,30}$",
    "Use 3 to 30 letters, digits or underscores.",
)


class AccountManager(UserManager):
    def get_by_natural_key(self, username):
        # Sign in is case insensitive because usernames are stored in lowercase.
        return self.get(username=(username or "").strip().lower())


class User(AbstractUser):
    """One account per person. The role decides which pages and actions are allowed."""

    class Role(models.TextChoices):
        DISPATCHER = "dispatcher", "Dispatcher"
        DRIVER = "driver", "Driver"

    username = models.CharField(
        max_length=30,
        unique=True,
        validators=[USERNAME_VALIDATOR],
        error_messages={"unique": "That username is already taken."},
    )
    display_name = models.CharField(max_length=80)
    role = models.CharField(max_length=20, choices=Role.choices)

    objects = AccountManager()

    REQUIRED_FIELDS = ["display_name", "role"]

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(role__in=["dispatcher", "driver"]), name="account_role_is_known"),
        ]

    @classmethod
    def normalize_username(cls, username):
        return super().normalize_username(username).strip().lower()

    def save(self, *args, **kwargs):
        self.username = self.normalize_username(self.username)
        self.display_name = self.display_name.strip()
        super().save(*args, **kwargs)

    @property
    def is_dispatcher(self):
        return self.role == self.Role.DISPATCHER

    @property
    def is_driver(self):
        return self.role == self.Role.DRIVER

    def __str__(self):
        return self.display_name or self.username
