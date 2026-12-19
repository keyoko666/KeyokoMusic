<div align="center">
  <img src="icons/rei_chibi.png" width="104" alt="Иконка Keyoko Music">
  <h1>Keyoko Music 2.0</h1>
  <p>Плеер для Windows с поиском на YouTube, SoundCloud и VK · RU / EN</p>
  <p><a href="https://github.com/keyoko666/KeyokoMusic/releases"><b>Скачать Keyoko Music 2.0 для Windows x64</b></a></p>
  <p>Один EXE · Python и VLC уже внутри · One portable Windows app</p>
</div>

## Интерфейс

| [![Главный экран с обложкой и плейлистом](screenshots/01_main.png)](screenshots/01_main.png) | [![Активная строка песни и бегунки в виде черепов](screenshots/02_lyrics.png)](screenshots/02_lyrics.png) |
| :---: | :---: |
| **Плеер** · обложка, очередь и «Моя волна» | **Живой текст** · подсветка строки в такт музыке |
| [![Прозрачная библиотека со списком избранного](screenshots/03_library.png)](screenshots/03_library.png) | [![Выбор из восьми тем, шрифтов и элементов управления](screenshots/04_settings.png)](screenshots/04_settings.png) |
| **Библиотека** · треки со звёздочкой | **Настройки** · восемь тем и свои шрифты |

Нажмите на снимок, чтобы открыть его в полном размере.

## Быстрый запуск на Windows x64

1. Скачайте [KeyokoMusic_v2.0.exe](https://github.com/keyoko666/KeyokoMusic/releases/download/v2.0.0/KeyokoMusic_v2.0.exe) из **Releases → Assets** и сохраните в отдельную папку с правами на запись.
2. Запустите EXE и выберите язык. Python, звуковой движок VLC и Deno уже входят в сборку. При запуске файлы распаковываются во временную папку, поэтому окно может появиться с небольшой задержкой.

Для онлайн-поиска и потоковой музыки нужен интернет. Локальные файлы и сохранённые треки можно слушать без сети.

**English** · Download the EXE from Releases, save it in a writable folder and launch it. Select **EN** on first run. Python, VLC and Deno are bundled.

## Язык интерфейса · Interface language

При первом запуске выберите **RU (Русский)** или **EN (English)**. Плеер запомнит выбор. Чтобы переключиться позже, откройте **Настройки → Язык / Language**. Изменение применяется сразу, без перезапуска и остановки трека.

Choose **RU (Русский)** or **EN (English)** on first launch. To switch later, go to **Settings → Язык / Language**. Your choice is saved immediately and playback continues.

## Музыка

- **Поиск** по названию, исполнителю или ссылке на YouTube, SoundCloud и VK
- **Прозрачная «Библиотека»** с плейлистами, обложками и коллекцией «Треки со звёздочкой». Фон остаётся виден при переходе между экранами
- **Офлайн-режим** для локальных файлов и уже скачанных треков. Если загрузка прервалась, в настройках можно повторить её кнопкой «Скачать треки»
- **Синхронизированные тексты** с подсветкой текущей строки, когда для песни доступен текст с временными метками
- **«Моя волна»** для подбора музыки по настроению и истории прослушиваний

## Оформление

Выберите тему и оставьте шрифт в режиме «Авто», чтобы он менялся вместе с ней. Можно вручную выбрать другой шрифт, выбрать собственные обои из фото или видео, настроить прозрачность панелей и переключить бегунки громкости и перемотки между обычными и тематическими.

| Тема | Шрифт | Тема | Шрифт |
| --- | --- | --- | --- |
| Dark / Gothic | Manrope | Glass | Onest |
| Emo / Cyber-Purple | Exo 2 | Aurora | Golos Text |
| Rei Ayanami Vibe | Nunito Sans | Sunset | Rubik |
| AMOLED | Inter | Sakura | Comfortaa |

## Запуск из исходников на Windows x64

1. Установите [Python 3.12 x64](https://www.python.org/downloads/windows/) и добавьте Python в PATH.
2. Установите [VLC Media Player x64](https://www.videolan.org/vlc/download-windows.html). Пакет `python-vlc` использует библиотеку libVLC из установленного плеера. Разрядность Python и VLC должна совпадать.
3. На странице репозитория выберите **Code → Download ZIP**. Распакуйте архив в папку с правами на запись и откройте PowerShell рядом с `requirements.txt`.
4. Создайте окружение и установите зависимости.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

5. Запустите плеер из той же папки. Для следующих запусков достаточно этой команды.

   ```powershell
   .\.venv\Scripts\python.exe ".\код для плеера2.0.py"
   ```

Если VLC установлен в нестандартный каталог, задайте в PowerShell переменную `$env:VLC_DIR` с путём к папке, где лежит `libvlc.dll`, и повторите запуск.

## Загрузки и приватность

По умолчанию музыка сохраняется в `downloads` рядом с плеером. Чтобы сменить место хранения, откройте **Настройки → Треки со звёздочкой → Выбрать папку**, выберите отдельный каталог и сохраните настройки. Старые файлы останутся на месте. Снятие звёздочки может удалить скачанную копию.

Доступность поиска и загрузок зависит от сервиса и прав доступа к треку. Сохраняйте только музыку, которую вам разрешено скачивать. Для части запросов VK и YouTube может потребоваться авторизация. Плеер может использовать cookies браузера или локальные файлы `cookies.txt` и `vk_cookies.txt`.

Плейлисты, избранное, история и настройки хранятся локально в `music_player_config.json`. Не прикладывайте к сообщениям об ошибках конфиг, его резервные копии, cookies, токены и необработанные логи.

## Разработка

Для запуска тестов в созданном окружении выполните `.\.venv\Scripts\python.exe -m unittest -v test_keyoko test_languages`. Для сборки нужен VLC 3.0.23 x64 с модулями в папке `plugins`. Скрипт подготовки скачивает Deno 2.9.9 x64 и сверяет SHA-256. Из корня проекта выполните команды ниже.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe prepare_deno.py
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm KeyokoMusic.spec
```

Готовый файл появится в `dist\KeyokoMusic_v2.0.exe`.

Для автономной проверки запустите EXE с параметром `--self-test`. Код возврата 0 означает, что загрузились встроенные библиотеки VLC и шрифты, запустился Deno и тестовая аудиозапись воспроизвелась без вывода звука.

## Open Source

Исходный код Keyoko Music распространяется по [лицензии MIT](LICENSE). При распространении копий сохраняйте уведомление об авторских правах и текст лицензии.

Шрифты распространяются по SIL Open Font License 1.1. Уведомления авторов и условия находятся в [fonts](fonts/). Сторонние библиотеки имеют собственные лицензии. Подробности о составе и лицензиях готовой сборки приведены в [THIRD_PARTY.md](THIRD_PARTY.md).

## Создатели

**Keyoko** — автор и создатель проекта<br>
**Varya** — арт и иконка

### Команда ИИ-моделей

- GPT-6.3 Astra
- z-ai/glm-5.3 & DeepSeek-V4.1-Flash-1214
- DeepSeek-V4-Pro-0813 & DeepSeek-V4.1-Flash-1214
- Gemini (главный помощник Keyoko)
- Qwen 3.7 Plus
