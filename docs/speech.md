# Локальная речь на русском

В базовой установке Vosk принимает команды, eSpeak NG читает ответы. Для более точного распознавания можно отдельно подключить Zipformer, для озвучки — Piper или RHVoice. Эти дополнения работают без аккаунта. Параметр облачных ответов по-прежнему определяет, куда отправляется текст вопроса.

Все команды ниже выполняйте из корня проекта после [базовой установки](../README.md). Проверено с Python 3.14 на Arch Linux x86_64. Модели, библиотеки и архивы остаются в локальной папке `.speech`. Контрольные суммы закрепляют версии проверенных здесь архивов. Перед распространением моделей проверьте их лицензии.

## Распознавание

```bash
(
  set -eu
  uv pip install --python .venv/bin/python --only-binary :all: \
    sherpa-onnx==2.0.4 numpy==2.6.0 webrtcvad-wheels==2.0.14.post1
  mkdir -p .speech
  cd .speech
  model=sherpa-onnx-small-zipformer-ru-2024-09-18
  curl --proto '=https' --proto-redir '=https' -fSL \
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$model.tar.bz2" -o "$model.tar.bz2"
  echo "f766cea7df7e7204a5eac9edfba2d05e7546523a88e803f4a110b1865358d51a  $model.tar.bz2" | sha256sum -c -
  tar -xjf "$model.tar.bz2" "$model"/{encoder.int8.onnx,decoder.onnx,joiner.int8.onnx,tokens.txt}
)
```

Перезапустите панель и включите «Настройки → Улучшенное распознавание · Zipformer». [Модель sherpa-onnx](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/zipformer-transducer-models.html) загружается в фоне без включения микрофона. Первый ответ может задержаться. На маломощном NUC загрузка заняла около 19 секунд. Флажок можно снять для экономии памяти.

По F4, в «Диалоге ×3» и «Разговоре» модель принимает до 12 секунд звука на реплику. Учитываются 320 мс перед началом речи и пауза около 0,8 с. Вход закрывается до распознавания собранной фразы. Ожидание имени, прерывание, проверка микрофона и режим с определением говорящего используют Vosk. Вызов по имени включается отдельно. Esc останавливает разговор.

## Озвучка

После установки перезапустите панель, включите озвучку и выберите нужный пункт в «Настройки → Голос». Чтобы вернуть исходный голос, выберите «Обычный».

### Дмитрий · Piper

[Нейросетевой голос](https://huggingface.co/rhasspy/piper-voices/blob/main/ru/ru_RU/dmitri/medium/MODEL_CARD) требует больше времени на подготовку ответа. Синтезатор работает в отдельном окружении. Во время воспроизведения предыдущего предложения готовится следующее.

```bash
(
  set -eu
  mkdir -p .speech
  cd .speech
  uv venv --python /usr/bin/python3 piper
  uv pip install --python piper/bin/python --only-binary :all: piper-tts==1.9.3
  model=vits-piper-ru_RU-dmitri-medium
  curl --proto '=https' --proto-redir '=https' -fSL \
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/$model.tar.bz2" -o "$model.tar.bz2"
  echo "c86d0803737de13d441923ff3b3f309482fab8d7af3ec85949942809eb9a3660  $model.tar.bz2" | sha256sum -c -
  tar -xjf "$model.tar.bz2"
)
```

### Александр · RHVoice

Подходит для быстрых ответов. Ниже приведён вариант для Arch с актуальной базой пакетов. Команды распаковывают выбранные пакеты локально без прав администратора.

```bash
(
  set -euo pipefail
  mkdir -p .speech/rhvoice
  cd .speech/rhvoice
  pacman -Sp --print-format '%n %f %h %l' rhvoice rhvoice-language-russian rhvoice-voice-aleksandr-hq |
  while read -r package name sha url
  do
    case "$package" in
      rhvoice|libsonic|libao|rhvoice-language-russian|rhvoice-voice-aleksandr-hq)
        curl --proto '=https' --proto-redir '=https' -fsSL "$url" -o "$name"
        printf '%s  %s\n' "$sha" "$name" | sha256sum -c -
        bsdtar -xf "$name" usr
        ;;
    esac
  done
)
```

Для ответов длиннее 90 символов Piper и RHVoice используют перенесённое из YaJarvis [деление на части](../scheduler/src/vendor/speech_parts.rs). Соберите текущую версию через `scheduler/build build --release --locked`. Фрагменты передаются через стандартный ввод. Программа учитывает кавычки, инициалы, адреса и десятичные дроби. Без подходящей сборки синтезатор принимает ответ целиком. Предел озвучки этих двух голосов — 1500 символов. Синтез начинается после получения текста ответа.

## Проверка без микрофона и наушников

```sh
python -B test_recognition.py
python -B test_wake.py
# Следующая проверка требует Zipformer
python -B test_wake.py --neural
python -B test_wake.py --custom --neural
# Сравнение на восьми синтетических фразах требует Vosk, Zipformer и RHVoice
.venv/bin/python -B -m tools.check_speech
# Для установленного синтезатора можно проверить выход в байтах
printf 'Доброе утро.' | .speech/piper/bin/python -B synth.py --pcm piper | wc -c
printf 'Доброе утро.' | python -B synth.py --pcm rhvoice | wc -c
```

Тесты подают синтетические фразы вместо микрофона и подменяют проигрыватель. При отсутствии дополнительных моделей соответствующие проверки в `test_recognition.py` пропускаются. Сравнить разборчивость речи в комнате, влияние Bluetooth и фоновый звук телевизора можно только на настоящем оборудовании.
