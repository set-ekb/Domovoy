//! Sentence grouping from YaJarvis 123a8b4, MIT, copyright 2026 newfpv.
//! The Linux adapter handles rendering, playback and interruption separately.
/// Короче ответ просим целиком: ждать почти нечего, а интонация цельнее.
const WHOLE: usize = 90;
/// Первая часть — не короче: обрывок вроде «Да.» кончится раньше, чем успеет подготовиться следующая.
const FIRST: usize = 25;
/// Вторая — средняя: она должна подготовиться, пока звучит короткая первая.
const SECOND: usize = 140;
/// Остальное — крупно: меньше запросов и ровнее речь.
const REST: usize = 280;
/// После этих слов точка предложения не заканчивает.
const SHORTENED: &[&str] = &[
    "г", "гг", "в", "вв", "ул", "д", "кв", "корп", "стр", "рис", "им", "т", "е", "п", "к", "н", "э", "др", "пр", "см",
    "напр", "проф", "акад", "св", "оз", "обл", "пос", "mr", "mrs", "ms", "dr", "st", "vs", "no",
];

/// Кончается ли предложение знаком `mark` между `before` и `after`.
fn ends(before: &str, mark: char, after: &str) -> bool {
    let rest = after.trim_start_matches(['.', '!', '?', '…', '»', '"', '”', ')', '\'']);
    if !rest.starts_with(char::is_whitespace) {
        return false; // «3.14», «yandex.ru», «?!»
    }
    let quoted = before.matches('«').count() > before.matches('»').count();
    if quoted && !after[..after.len() - rest.len()].contains('»') {
        return false; // прямая речь внутри предложения
    }
    if rest.trim_start().starts_with(char::is_lowercase) {
        return false;
    }
    if mark != '.' {
        return true;
    }
    let word = before.rsplit(|c: char| !c.is_alphanumeric()).next().unwrap_or("");
    let line = before.rsplit('\n').next().unwrap_or("").trim();
    let initial = word.chars().count() == 1 && word.chars().all(char::is_uppercase);
    let numbering = word == line && word.len() <= 2 && word.chars().all(|c| c.is_ascii_digit());
    !(initial || numbering || SHORTENED.contains(&word.to_lowercase().as_str()))
}

fn sentences(text: &str) -> Vec<&str> {
    let (mut out, mut from) = (vec![], 0);
    for (i, c) in text.char_indices() {
        let next = i + c.len_utf8();
        let stop = c == '\n' || matches!(c, '.' | '!' | '?' | '…') && ends(&text[from..i], c, &text[next..]);
        if stop && next > from {
            // Кавычка или скобка после точки остаётся в своём предложении.
            let tail = text[next..].len() - text[next..].trim_start_matches(['.', '!', '?', '…', '»', '"', '”', ')', '\'']).len();
            let end = if c == '\n' { next } else { next + tail };
            out.push(&text[from..end]);
            from = end;
        }
    }
    out.push(text.get(from..).unwrap_or(""));
    out.retain(|s| s.chars().any(char::is_alphanumeric));
    out
}

/// Разбить ответ на части для озвучки. Слова не теряются и не переставляются.
pub fn split(text: &str) -> Vec<String> {
    let text = text.trim();
    let sentences = sentences(text);
    if text.chars().count() <= WHOLE || sentences.len() < 2 {
        return vec![text.to_owned()];
    }
    let mut parts: Vec<String> = vec![];
    for sentence in sentences {
        let sentence = sentence.trim();
        let long = |part: &str| part.chars().count();
        let count = parts.len();
        match parts.last_mut() {
            Some(part) if match count {
                1 => long(part) < FIRST,
                2 => long(part) + long(sentence) < SECOND,
                _ => long(part) + long(sentence) < REST,
            } => {
                part.push(' ');
                part.push_str(sentence);
            }
            _ => parts.push(sentence.to_owned()),
        }
    }
    parts
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_first_sentence_goes_alone_and_the_rest_in_large_parts() {
        let text = "Завтра в Москве облачно и прохладно. Днём около минус пяти градусов. К вечеру пойдёт небольшой снег. Возьмите шапку!";
        assert_eq!(split(text), [
            "Завтра в Москве облачно и прохладно.",
            "Днём около минус пяти градусов. К вечеру пойдёт небольшой снег. Возьмите шапку!",
        ]);
        let long = format!("Начинаем рассказ про город. {}", "Это ещё одно предложение средней длины. ".repeat(20));
        let parts = split(&long);
        assert!(parts.len() > 3 && parts[1].chars().count() <= SECOND && parts[2..].iter().all(|p| p.chars().count() <= REST), "{parts:?}");
        assert_eq!(parts.join(" "), long.trim(), "слова не теряются");
    }

    #[test]
    fn short_answers_and_single_sentences_are_not_torn() {
        for text in ["Да. Сейчас минус пять.", "", "Просто очень длинное предложение без единой точки внутри, которое тянется и тянется, пока не кончится само собой"] {
            assert_eq!(split(text), [text]);
        }
        let text = "Да. Сейчас минус пять градусов, ветер слабый. Завтра будет теплее, но пойдёт дождь, поэтому возьмите зонт.";
        assert_eq!(split(text)[0], "Да. Сейчас минус пять градусов, ветер слабый.", "обрывок присоединяем к следующему");
    }

    #[test]
    fn dots_inside_a_sentence_do_not_end_it() {
        for text in [
            "Число пи примерно равно 3.14 или чуть больше",
            "Музей им. Пушкина на ул. Волхонка, д. 12 открыт",
            "Стихи написал А. С. Пушкин в деревне",
            "Подробности на yandex.ru и в приложении",
            "Он спросил: «Уже? Правда?» и ушёл",
            "Подождите… сейчас проверю",
        ] {
            assert_eq!(sentences(text), [text]);
        }
        assert_eq!(sentences("1. Молоко\n2. Хлеб"), ["1. Молоко\n", "2. Хлеб"]);
        assert_eq!(sentences("Он сказал: «Пора.» Все ушли."), ["Он сказал: «Пора.»", " Все ушли."]);
    }

}
