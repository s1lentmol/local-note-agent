#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ -e .env ] || [ -L .env ]; then
    echo '.env already exists'
    exit 0
fi
umask 077
password=$(openssl rand -hex 24)
temp=$(mktemp .env.init.XXXXXXXX)
trap 'rm -f "$temp"' EXIT
sed "s/replace-with-local-password/$password/g" .env.example > "$temp"
if ln "$temp" .env; then
    echo 'Created .env (0600)'
elif [ -e .env ] || [ -L .env ]; then
    echo '.env already exists'
else
    exit 1
fi
