#!/usr/bin/env bash
# Render build: install, build CSS, collect static files, then create and seed a fresh database.
# The disk resets on every deploy and restart, so the app always starts from this seeded state.
set -o errexit

pip install -r requirements.txt
python manage.py tailwind build
python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py seed_demo --force --tonight
