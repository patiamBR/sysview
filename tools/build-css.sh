#!/bin/bash
# Gera app/static/css/tailwind.css (substitui o Tailwind via CDN). Rode após mudar classes no HTML/JS.
cd "$(dirname "$0")" && npx -y tailwindcss@3.4.17 -c tailwind.config.js -i tailwind.in.css -o ../app/static/css/tailwind.css --minify
