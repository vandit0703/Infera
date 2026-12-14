from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from flask_wtf import FlaskForm
from wtforms import EmailField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, Length
from sqlalchemy import func

from app.extensions import db
from app.models import User

settings_bp = Blueprint("settings", __name__, url_prefix="/settings")


class ProfileForm(FlaskForm):
    name = StringField("Full name", validators=[DataRequired(), Length(max=120)])
    email = EmailField("Email", validators=[DataRequired(), Email(), Length(max=255)])
    submit = SubmitField("Save profile")


class PasswordForm(FlaskForm):
    current_password = PasswordField("Current password", validators=[DataRequired()])
    password = PasswordField("New password", validators=[DataRequired(), Length(min=10, max=128)])
    confirm_password = PasswordField("Confirm new password", validators=[DataRequired(), EqualTo("password")])
    submit = SubmitField("Change password")


@settings_bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    profile_form = ProfileForm()
    password_form = PasswordForm()
    if request.form.get("form_type") == "profile" and profile_form.validate_on_submit():
        email = profile_form.email.data.strip().lower()
        duplicate = User.query.filter(func.lower(User.email) == email, User.id != current_user.id).first()
        if duplicate:
            profile_form.email.errors.append("That email is already in use.")
        else:
            current_user.name = profile_form.name.data.strip()
            current_user.email = email
            db.session.commit()
            flash("Profile updated.", "success")
            return redirect(url_for("settings.index"))
    if request.form.get("form_type") == "password" and password_form.validate_on_submit():
        if not current_user.check_password(password_form.current_password.data):
            password_form.current_password.errors.append("Current password is incorrect.")
        else:
            current_user.set_password(password_form.password.data)
            db.session.commit()
            flash("Password changed.", "success")
            return redirect(url_for("settings.index"))
    profile_form.name.data = profile_form.name.data or current_user.name
    profile_form.email.data = profile_form.email.data or current_user.email
    return render_template("settings/index.html", profile_form=profile_form, password_form=password_form)