from django import forms

from league.models import Player

from .people import email_in_other_org

LOGIN_EMAIL_HINT = "This is their login email."


class PlayerForm(forms.Form):
    name = forms.CharField(max_length=120)
    email = forms.EmailField(required=False, widget=forms.EmailInput(attrs={"autocapitalize": "none"}))

    def __init__(self, data=None, *, org, instance: Player | None = None):
        super().__init__(data, initial={"name": instance.name, "email": instance.email} if instance else None)
        self.org = org
        self.instance = instance
        if instance and instance.user_id:
            self.fields["email"].disabled = True
            self.fields["email"].help_text = LOGIN_EMAIL_HINT

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        if not email or self.fields["email"].disabled:
            return email
        others = Player.objects.filter(organization=self.org, email__iexact=email)
        if self.instance:
            others = others.exclude(pk=self.instance.pk)
        other = others.first()
        if other:
            raise forms.ValidationError(f"{other.name} already uses that email.")
        if email_in_other_org(self.org, email):
            raise forms.ValidationError("That email belongs to an account in another organization.")
        return email
