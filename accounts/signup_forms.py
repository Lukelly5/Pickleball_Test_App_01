from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import Organization, User
from .signup import CLUB_TAKEN, EXISTING_ACCOUNT, club_name_taken, demo_club, email_taken

NO_DEMO_CLUB = "There's no demo club to join right now. Ask your league for its join link."


class SignupForm(forms.Form):
    """Sign-up for an admin (starts a club) or a player (joins one). With a club, player only."""

    role = forms.ChoiceField(
        choices=[("admin", "I run a league"), ("player", "I'm a player")],
        widget=forms.RadioSelect,
        initial="admin",
        label="I am signing up as",
    )
    club_name = forms.CharField(max_length=200, required=False, label="Club name")
    name = forms.CharField(max_length=120, required=False, label="Your name")
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={"autocomplete": "email", "autocapitalize": "none"})
    )
    password = forms.CharField(
        strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )

    def __init__(self, data=None, *, club: Organization | None = None):
        super().__init__(data)
        self.club = club  # from a join link
        self.target_club = club  # the club a player joins; set in clean()
        if club is not None:
            # A join link always signs up a player in that club, whatever was posted.
            del self.fields["role"]
            del self.fields["club_name"]

    @property
    def role_value(self) -> str:
        if self.club is not None:
            return "player"
        return self.cleaned_data.get("role", "")

    def clean_email(self):
        email = self.cleaned_data["email"]
        if email_taken(email):
            raise ValidationError(EXISTING_ACCOUNT, code="existing_account")
        return email

    def clean(self):
        data = super().clean()
        role = self.role_value
        if role == "admin":
            club_name = data.get("club_name", "").strip()
            if not club_name:
                self.add_error("club_name", "Enter your club's name.")
            elif club_name_taken(club_name):
                self.add_error("club_name", CLUB_TAKEN)
        elif role == "player":
            if not data.get("name", "").strip():
                self.add_error("name", "Enter your name.")
            if self.target_club is None:
                self.target_club = demo_club()
                if self.target_club is None:
                    raise ValidationError(NO_DEMO_CLUB)
        password = data.get("password")
        if password:
            candidate = User(email=data.get("email", ""), first_name=data.get("name", ""))
            try:
                validate_password(password, user=candidate)
            except ValidationError as error:
                self.add_error("password", error)
        return data
