# TgWsProxy core (vendored)

Исходники ядра [Flowseal/tg-ws-proxy](https://github.com/Flowseal/tg-ws-proxy) версии `v1.12.0`
(каталог `proxy/`, лицензия MIT — см. `LICENSE`).

Используется в Slotar как встроенный локальный MTProto-прокси для Telegram Desktop:
запускается внутри процесса Slotar из `src/core/tgwsproxy.py`. Оригинальные tray-обёртки
(`windows.py`, `ui/`, `utils/`) не входят в поставку.
