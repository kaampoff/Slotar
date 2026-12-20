# SlotarMicMixer VST 2.4

x64 VST 2.4 плагин для EqualizerAPO. Читает `Local\SlotarSoundpadPCM` (int16 stereo 48 кГц, кольцо 192000 кадров) в фоновом потоке и подмешивает звук саундпада в микрофон. Если mapping не открыт или данных нет, микрофон проходит без изменений.

Параметр `Soundpad Level` (0..1, по умолчанию 1.0) задаёт линейный gain для звука саундпада. Для sample rate, отличного от 48000, используется линейный ресемплинг с дробной фазой. Для обновления `read_pos` представление mapping открывается с доступом на запись (FILE_MAP_ALL_ACCESS), при этом сэмплы плагин не изменяет; view только для чтения не позволяет выполнить CAS для `read_pos`.

## Сборка

MSVC (x64 Native Tools Command Prompt for VS):

```bat
cd native\SlotarMicMixer
build.bat
```

Или вручную:

```bat
cl /nologo /std:c++20 /O2 /EHsc /LD SlotarMicMixer.cpp /Fe:..\..\src\resources\SlotarMicMixer.dll
```

CMake:

```bat
cmake -S native\SlotarMicMixer -B native\SlotarMicMixer\build -A x64
cmake --build native\SlotarMicMixer\build --config Release
```

Внешний VST SDK не требуется. Результат: `src\resources\SlotarMicMixer.dll`.

## Проверка плагина

```bat
python -m unittest tests.test_slotar_mic_mixer -v
```

Лог загрузки плагина пишется в `C:\ProgramData\Slotar\SlotarMicMixer_load.log`, если эта папка создана Slotar с правами на запись (SYSTEM/Administrators/Users/LocalService); иначе используется fallback `%TEMP%\SlotarMicMixer_load.log`. Запись идёт только из dispatcher (`effOpen`, `effSetSampleRate`, `effSetBlockSize`, `effMainsChanged`, `effClose`) и фонового потока (`mapping opened`, `mapping not available retry=...`). В строке `effClose` и `effMainsChanged` выводятся `process_calls`, `frames_mixed`, `frames_bypass`, `mapping_retries`, `overruns`, `last_available`. В `processReplacing` файловых операций, аллокаций, блокировок и WinAPI нет.

## Ручная проверка в EqualizerAPO

1. Установить EqualizerAPO и выбрать в его Configurator нужный физический микрофон.
2. Скопировать `src\resources\SlotarMicMixer.dll` в `C:\Program Files\EqualizerAPO\config\SlotarMicMixer.dll`.
3. В `C:\Program Files\EqualizerAPO\config\config.txt` добавить секцию для конкретного микрофона (GUID подставить свой):

```text
Device: {d5c58bbd-bee8-4dd7-b18f-2ea23c511249}
VSTPlugin: Library "C:\Program Files\EqualizerAPO\config\SlotarMicMixer.dll"
```

4. Перезапустить службу Windows Audio или компьютер, затем Discord/игру.
5. Запустить Slotar, открыть саундпад и включить звук. В `%TEMP%\SlotarMicMixer_load.log` должны появиться `mapping opened`, а после остановки или закрытия `frames_mixed` больше 0.
6. Проверить микрофон на слух: в Discord или при прослушивании микрофона слышны голос и звук саундпада. После остановки саундпада голос идёт без изменений. Повторный запуск звука работает без перезапуска audiodg.
