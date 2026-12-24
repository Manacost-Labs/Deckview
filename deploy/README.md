# Развёртывание на сервере

Публичный адрес API — `https://api.decks.hs-manacost.ru`. Прежний `blizzcore.ru`
выведен из эксплуатации.

## 1. Запуск приложения (Gunicorn)

Из корня проекта:

```bash
cd /home/ubuntu/Deckview
./deploy/run_web.sh
```

Или с явным путём к venv:

```bash
.venv/bin/gunicorn -w 2 -b 127.0.0.1:5000 --timeout 120 deckview.web.application:app
```

Рекомендуется запускать через systemd (см. ниже).

## 2. Адрес и nginx

Читатель → региональный узел (Новосибирск, в запасе Лондон) → nginx сервера
приложения → `127.0.0.1:5000`. Напрямую на сервер адрес не направлен: из
российских домашних сетей он не отвечает. Программы на самом сервере идут сразу
в локальный nginx через строку `/etc/hosts`:
`151.80.21.140 api.decks.hs-manacost.ru`.

| Файл в репозитории | Куда установлен |
|---|---|
| `nginx/api-origin.conf` | сервер приложения, `/etc/nginx/conf.d/deckview-api.conf` |
| `nginx/api-edge.conf` | оба узла, `/etc/nginx/conf.d/71-deckview-api.conf` |
| `sync-api-cert-to-edges.sh` | сервер приложения, `/usr/local/sbin/sync-decks-api-cert-to-edges` |

- **Правка конфигурации.** Скопируйте файл, затем `sudo nginx -t && sudo systemctl reload nginx`.
- **Сертификат.** certbot получает его через DNS-01 и после продления сам
  раскладывает по узлам тем же скриптом. Проверка: `sudo certbot renew --dry-run
  --cert-name api.decks.hs-manacost.ru`.
- **Узел недоступен.** Смените A-запись `api.decks.hs-manacost.ru` в Cloudflare
  с `186.246.28.244` на `57.129.183.118`: второй узел настроен так же, TTL 60 секунд.
- **Наружу открыт только API.** Панели `/admin` и `/dashboard` nginx не отдаёт, и
  так должно оставаться: у `/admin` нет входа по паролю. Чтобы открыть её:

  ```bash
  ssh -L 5000:127.0.0.1:5000 <сервер приложения>
  # затем http://127.0.0.1:5000/admin
  ```

## 3. Systemd

Готовые unit-файлы находятся в `deploy/systemd/` и используют package
entrypoints без корневых Python-алиасов. Установите их:

```bash
sudo cp deploy/systemd/*.service deploy/systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now deckview-bot deckview-web deckview-worker
sudo systemctl enable --now deckview-card-snapshot.timer
```

Для включения нативного Rust-рендера с безопасным Pillow fallback установите
общий drop-in для трёх процессов, которые могут собирать изображения:

```bash
for service in deckview-bot deckview-web deckview-worker; do
  sudo install -d "/etc/systemd/system/${service}.service.d"
  sudo install -m 0644 deploy/systemd/deckview-rust-renderer.conf \
    "/etc/systemd/system/${service}.service.d/rust-renderer.conf"
done
sudo systemctl daemon-reload
sudo systemctl restart deckview-bot deckview-web deckview-worker
```

Перед перезапуском установите wheel `deckview_core` в используемое сервисами
виртуальное окружение. Не задавайте `DECKVIEW_RUST_REQUIRED` в production: этот
флаг предназначен только для CI, smoke-тестов и бенчмарков без fallback.
