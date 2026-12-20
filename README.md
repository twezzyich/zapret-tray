# zapret-tray

GUI и трей-менеджер для сборки zapret-discord-youtube (Windows).

## Возможности
- выбор папки со сборкой и стратегии (.bat)
- запуск и остановка из окна или из трея
- индикатор статуса (поддерживаются winws.exe и winws2.exe)
- проверка доступности Discord
- автозапуск при входе в Windows (через Планировщик задач)

## Установка
pip install pystray pillow

## Запуск
python zapret_tray.py

Нужны права администратора (запросятся автоматически).
Проверено на zapret-discord-youtube 2.0.0.
