// Copyright 2026 Roy Woods
use crate::config::{default_config, MatchConfig};
use crate::identifier_quality::assess_identifier;
use crate::models::{NameObservation, NameParse, NormalizedPerson, Person};
use caseless::Caseless;
use regex::Regex;
use unicode_normalization::char::canonical_combining_class;
use unicode_normalization::UnicodeNormalization;
use unicode_properties::{GeneralCategory, UnicodeGeneralCategory};

fn casefold(value: &str) -> String {
    value.chars().default_case_fold().collect()
}

pub fn words(value: &str) -> String {
    let nfc: String = value.nfc().collect();
    casefold(&nfc)
        .replace('-', " ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

pub fn folded(value: &str) -> String {
    words(value)
        .nfkd()
        .filter(|c| canonical_combining_class(*c) == 0)
        .collect()
}

pub fn canonical(value: &str) -> String {
    let folded = folded(value);
    let re = Regex::new(r"\w+").expect("word regex");
    re.find_iter(&folded)
        .map(|m| m.as_str().to_uppercase())
        .collect::<Vec<_>>()
        .join(" ")
}

pub fn observed_names(person: &Person) -> Vec<NameObservation> {
    vec![NameObservation::from_person(
        &person.given_name,
        &person.family_name,
        format!("synthetic:{}", person.source),
    )]
}

pub fn name_variants(observation: &NameObservation, config: &MatchConfig) -> Vec<NameParse> {
    let given_text = observation.given.join(" ");
    let given: Vec<String> = canonical(&given_text)
        .split_whitespace()
        .map(|s| s.to_string())
        .collect();
    let family_tokens: Vec<String> = canonical(observation.family.as_deref().unwrap_or(""))
        .split_whitespace()
        .map(|s| s.to_string())
        .collect();
    let family = family_tokens.join(" ");
    let mut tokens = given.clone();
    tokens.extend(family_tokens.clone());
    let mut result = vec![NameParse {
        kind: "declared".into(),
        given_tokens: given.clone(),
        family_tokens: if family.is_empty() {
            Vec::new()
        } else {
            vec![family.clone()]
        },
        provenance: observation.provenance.clone(),
        hypothesis: "FHIR-labeled".into(),
    }];
    for split in 1..tokens.len() {
        result.push(NameParse {
            kind: "token_boundary_hypothesis".into(),
            given_tokens: tokens[..split].to_vec(),
            family_tokens: tokens[split..].to_vec(),
            provenance: observation.provenance.clone(),
            hypothesis: "uncertain token role; never sufficient alone".into(),
        });
    }
    if config.enable_name_order_hypothesis && !given.is_empty() && !family.is_empty() {
        result.push(NameParse {
            kind: "given_family_order_hypothesis".into(),
            given_tokens: vec![family.clone()],
            family_tokens: given.clone(),
            provenance: observation.provenance.clone(),
            hypothesis: "explicit alternative only; never sufficient alone".into(),
        });
    }
    for (suffix, replacement, label) in &config.name_suffixes {
        if family == canonical(suffix) {
            result.push(NameParse {
                kind: "configured_suffix_hypothesis".into(),
                given_tokens: given.clone(),
                family_tokens: vec![canonical(replacement)],
                provenance: observation.provenance.clone(),
                hypothesis: label.clone(),
            });
        }
    }
    for (source, replacement, label) in &config.transliteration_mappings {
        if family == canonical(source) {
            result.push(NameParse {
                kind: "configured_transliteration_hypothesis".into(),
                given_tokens: given.clone(),
                family_tokens: vec![canonical(replacement)],
                provenance: observation.provenance.clone(),
                hypothesis: label.clone(),
            });
        }
    }
    result
}

pub fn parse_address(raw: &str) -> (String, String, String) {
    let text: String = raw.nfc().collect();
    let mut upper = text.to_uppercase();
    let mut unit = String::new();
    let unit_re = Regex::new(r"(?:APT|APARTMENT|UNIT|STE|SUITE|RM|ROOM|#)\s+([\w-]+)").unwrap();
    if let Some(caps) = unit_re.captures(&upper) {
        unit = caps.get(1).unwrap().as_str().to_string();
        let m = caps.get(0).unwrap();
        upper = format!("{} {}", &upper[..m.start()], &upper[m.end()..]);
    }
    let replacements = [
        ("STREET", "ST"),
        ("ROAD", "RD"),
        ("AVENUE", "AVE"),
        ("DRIVE", "DR"),
        ("BOULEVARD", "BLVD"),
        ("HIGHWAY", "HWY"),
        ("LANE", "LN"),
        ("COURT", "CT"),
        ("NORTH", "N"),
        ("SOUTH", "S"),
        ("EAST", "E"),
        ("WEST", "W"),
    ];
    let replaced = upper.replace('-', " ");
    let tokens: Vec<&str> = replaced.split_whitespace().collect();
    let mut house = String::new();
    let mut street_tokens = Vec::new();
    let house_re = Regex::new(r"^[0-9\u{FF10}-\u{FF19}]+[A-Z]?$").unwrap();
    for (index, token) in tokens.iter().enumerate() {
        if index == 0 && house_re.is_match(token) {
            house = (*token).to_string();
            continue;
        }
        let mapped = replacements
            .iter()
            .find(|(from, _)| from == token)
            .map(|(_, to)| *to)
            .unwrap_or(token);
        street_tokens.push(mapped.to_string());
    }
    (house, street_tokens.join(" "), unit)
}

pub fn nysiis(value: &str) -> String {
    let mut text: String = value
        .to_uppercase()
        .chars()
        .filter(|c| c.is_alphabetic())
        .collect();
    if text.is_empty() {
        return String::new();
    }
    for (a, b) in [
        ("MAC", "MCC"),
        ("KN", "N"),
        ("K", "C"),
        ("PH", "FF"),
        ("PF", "FF"),
        ("SCH", "SSS"),
    ] {
        if text.starts_with(a) {
            text = format!("{b}{}", &text[a.len()..]);
            break;
        }
    }
    for (a, b) in [
        ("EE", "Y"),
        ("IE", "Y"),
        ("DT", "D"),
        ("RT", "D"),
        ("RD", "D"),
        ("NT", "D"),
        ("ND", "D"),
    ] {
        if text.ends_with(a) {
            let keep = text.len() - a.len();
            text = format!("{}{b}", &text[..keep]);
            break;
        }
    }
    let first = text.chars().next().unwrap();
    nysiis_clean(&text, first)
}

fn nysiis_clean(text: &str, first: char) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut key = vec![first];
    let vowels = ['A', 'E', 'I', 'O', 'U'];
    for i in 1..chars.len() {
        let before = chars[i - 1];
        let ch = chars[i];
        let after = if i + 1 < chars.len() {
            chars[i + 1]
        } else {
            '\0'
        };
        let replacement = if ch == 'E' && after == 'V' {
            "AF".to_string()
        } else if vowels.contains(&ch) {
            "A".into()
        } else if ch == 'Q' {
            "G".into()
        } else if ch == 'Z' {
            "S".into()
        } else if ch == 'M' {
            "N".into()
        } else if ch == 'K' {
            if after == 'N' {
                "N".into()
            } else {
                "C".into()
            }
        } else if ch == 'S' && i + 2 < chars.len() && chars[i + 1] == 'C' && chars[i + 2] == 'H' {
            "SSS".into()
        } else if ch == 'P' && after == 'H' {
            "F".into()
        } else if (ch == 'H' || ch == 'W') && !vowels.contains(&before) {
            before.to_string()
        } else if ch == 'W' && vowels.contains(&before) {
            "A".into()
        } else if ch == 'H'
            && (!vowels.contains(&before)
                || (after != '\0' && !vowels.contains(&after))
                || after == '\0' && !vowels.contains(&after))
        {
            // Python: before not in AEIOU or after not in AEIOU. Empty after is not in AEIOU.
            before.to_string()
        } else {
            ch.to_string()
        };
        let last = key.last().unwrap().to_string();
        if replacement != last {
            key.extend(replacement.chars());
        }
    }
    let mut text: String = key.into_iter().collect();
    if text.ends_with('S') && text.len() > 1 {
        text.pop();
    }
    if text.ends_with("AY") && text.len() > 2 {
        text.truncate(text.len() - 2);
        text.push('Y');
    }
    if text.ends_with('A') && text.len() > 1 {
        text.pop();
    }
    let mut chars: Vec<char> = text.chars().collect();
    if chars.is_empty() {
        return first.to_string();
    }
    chars[0] = first;
    let rest: String = chars.iter().skip(1).take(8).collect();
    format!("{first}{rest}")
}

pub fn normalize(person: &Person) -> NormalizedPerson {
    normalize_with(person, None, &default_config())
}

pub fn normalize_with(
    person: &Person,
    observations: Option<&[NameObservation]>,
    config: &MatchConfig,
) -> NormalizedPerson {
    let history = observations
        .map(|o| o.to_vec())
        .unwrap_or_else(|| observed_names(person));
    let keys: Vec<NameParse> = history
        .iter()
        .flat_map(|observation| name_variants(observation, config))
        .collect();
    let declared_given = canonical(
        &person
            .given_name
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" "),
    );
    let declared_family = canonical(&person.family_name);
    let (house_number, street_key, unit) = parse_address(&person.address);
    let assessment = assess_identifier(person);
    let identifier = if assessment.block_exact
        && assessment.normalized_key.is_some()
        && !assessment.scope_label.is_empty()
    {
        Some((
            person.tenant.clone(),
            assessment.scope_label.clone(),
            assessment.normalized_key.clone().unwrap(),
        ))
    } else {
        None
    };
    let postal: String = person
        .postal_code
        .chars()
        .filter(|c| c.is_ascii() && c.is_ascii_digit())
        .take(5)
        .collect();
    NormalizedPerson {
        record: person.clone(),
        given_name: declared_given,
        family_name: declared_family.clone(),
        date_of_birth: person.date_of_birth,
        sex: canonical(&person.sex),
        street_key,
        house_number,
        unit,
        city: canonical(&person.city),
        postal_code: postal,
        identifier,
        nysiis_name: nysiis(&declared_family),
        name_history: history,
        name_keys: keys,
        identifier_assessment: Some(assessment),
    }
}

pub fn address_parts(value: &str) -> (String, String, String) {
    let mut person = Person::new("address", "", "");
    person.address = value.to_string();
    let normalized = normalize(&person);
    (
        normalized.house_number,
        normalized.street_key,
        normalized.unit,
    )
}

pub fn is_format_or_space(c: char) -> bool {
    matches!(
        c.general_category(),
        GeneralCategory::Format
            | GeneralCategory::Control
            | GeneralCategory::SpaceSeparator
            | GeneralCategory::LineSeparator
            | GeneralCategory::ParagraphSeparator
    )
}

pub fn is_nonspacing_mark(c: char) -> bool {
    c.general_category() == GeneralCategory::NonspacingMark
}
