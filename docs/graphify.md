# Граф кода «Домового»

[Graphify](https://github.com/Graphify-Labs/graphify) помогает найти функции, их вызовы и связанные тесты. Команда работает в репозитории разработки. Голосовая станция запускается независимо от графа и окружения Graphify.

## Установка в текущей копии проекта

Запускайте из корня рабочей копии Git. Нужны Python 3.11.5–3.14, uv и Git. Для проверки вызовов по тексту установите ripgrep. Версия [graphifyy 0.9.138](https://pypi.org/project/graphifyy/0.9.138/) закреплена в скрипте.

```sh
uv venv --python python3 .graphify-venv
uv pip install --python .graphify-venv/bin/python --only-binary :all: 'graphifyy==0.9.138'
python3 -B tools/graph.py build
```

Для короткой команды можно задать локальный псевдоним. Сначала убедитесь, что имя свободно.

```sh
git config --get alias.graph || git config --local alias.graph '!python3 -B tools/graph.py'
```

Все примеры работают и с префиксом `python3 -B tools/graph.py` вместо `git graph`.

## Поиск перед изменением

| Задача | Команда |
|---|---|
| Проверить актуальность без пересборки | `git graph status` |
| Найти определение захвата | `git graph def vision.py:capture` |
| Увидеть вызов из панели | `git graph chain Station.run vision.py:capture` |
| Узнать, где разбирается снимок | `git graph callers vision.py:describe` |
| Выбрать тесты | `git graph tests vision.py:capture` |
| Посмотреть связи кода пульта | `git graph query remote.html` |
| Найти функцию пульта в исходном HTML | `git graph def remote.html:request` |
| Пересобрать независимо от изменений | `git graph refresh` |
| Создать интерактивную карту | `git graph html` |

По умолчанию у `query` глубина 1 и бюджет 350 токенов. При необходимости используйте, например, `git graph query vision.py --depth 2 --budget 700`. Проверяйте пометки о сокращении ответа. Команда `callers` дополнительно сверяет совпадения через ripgrep. Динамические вызовы, сигналы Qt и код верхнего уровня могут отсутствовать в графе. Сверяйте важные выводы с исходниками и запускайте тесты.

## Что обрабатывается

Скрипт берёт текущее содержимое отслеживаемых файлов Python, Rust, JavaScript, TypeScript и оболочки, включая тесты. Учитываются три программы без расширения и встроенный скрипт из `remote.html`. При поиске сохраняются исходные имена и номера строк. Новые файлы попадают в индекс после добавления в Git. Символические ссылки, локальные базы, снимки, настройки и модели исключены.

Каждый запрос сверяет состав и содержимое кода. При изменениях Graphify заново разбирает временную выборку в режиме `--code-only` с одним рабочим процессом и пониженным приоритетом. Облачная модель не вызывается. Если сборка не удалась или код изменился во время обработки, запрос останавливается. Рабочий граф заменяется только после проверки полного результата. Постоянная служба и Git-хуки не устанавливаются.

Локальный индекс находится в `graphify-out/graph.json`. Карта `graphify-out/graph.html` — снимок на момент последнего запуска `git graph html`. Оба файла содержат сведения об исходниках и исключены из Git. В стандартном экспорте браузер запрашивает vis-network с unpkg.com. Для автономной карты можно один раз загрузить библиотеку. Скрипт проверит её по контрольной сумме из шаблона Graphify перед встраиванием.

```sh
mkdir -p .graphify-cache
curl --fail --location --proto '=https' 'https://unpkg.com/vis-network@9.1.6/standalone/umd/vis-network.min.js' -o .graphify-cache/vis-network-9.1.6.min.js
git graph html
```

Проверка самой интеграции выполняется командой `python3 -B -m unittest test_graph`. Проверка с настоящим индексом — `git graph callers vision.py:describe` и `git graph tests vision.py:capture`.
