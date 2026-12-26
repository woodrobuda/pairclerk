// Copyright 2026 Roy Woods
// Seeded synthetic generator matching src/pairclerk/synthetic.py (CPython random.Random).
use crate::models::{pair_key, Person, SyntheticDataset};
use chrono::NaiveDate;

const LAST: [&str; 16] = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Miller", "Davis", "Wilson", "Anderson",
    "Taylor", "Thomas", "Jackson", "White", "Harris", "Martin", "Thompson",
];

fn nick(given: &str) -> Option<&'static str> {
    match given {
        "James" => Some("Jim"),
        "Robert" => Some("Bob"),
        "William" => Some("Bill"),
        "Elizabeth" => Some("Liz"),
        "David" => Some("Dave"),
        "Thomas" => Some("Tom"),
        "Christopher" => Some("Chris"),
        "Joseph" => Some("Joe"),
        _ => None,
    }
}

/// CPython-compatible MT19937 used by random.Random.
pub struct PyRandom {
    mt: [u32; 624],
    index: usize,
}

impl PyRandom {
    pub fn new(seed: u64) -> Self {
        let mut rng = Self {
            mt: [0; 624],
            index: 624,
        };
        rng.seed_int(seed);
        rng
    }

    fn init_genrand(&mut self, s: u32) {
        self.mt[0] = s;
        for mti in 1..624 {
            self.mt[mti] = 1812433253u32
                .wrapping_mul(self.mt[mti - 1] ^ (self.mt[mti - 1] >> 30))
                .wrapping_add(mti as u32);
        }
        self.index = 624;
    }

    fn init_by_array(&mut self, init_key: &[u32]) {
        self.init_genrand(19650218);
        let mut i = 1usize;
        let mut j = 0usize;
        let mut k = 624.max(init_key.len());
        while k > 0 {
            self.mt[i] = (self.mt[i]
                ^ (self.mt[i - 1] ^ (self.mt[i - 1] >> 30)).wrapping_mul(1664525))
            .wrapping_add(init_key[j])
            .wrapping_add(j as u32);
            i += 1;
            j += 1;
            if i >= 624 {
                self.mt[0] = self.mt[623];
                i = 1;
            }
            if j >= init_key.len() {
                j = 0;
            }
            k -= 1;
        }
        k = 623;
        while k > 0 {
            self.mt[i] = (self.mt[i]
                ^ (self.mt[i - 1] ^ (self.mt[i - 1] >> 30)).wrapping_mul(1566083941))
            .wrapping_sub(i as u32);
            i += 1;
            if i >= 624 {
                self.mt[0] = self.mt[623];
                i = 1;
            }
            k -= 1;
        }
        self.mt[0] = 0x80000000;
    }

    fn seed_int(&mut self, seed: u64) {
        let mut n = seed;
        let mut key = Vec::new();
        if n == 0 {
            key.push(0);
        } else {
            while n > 0 {
                key.push((n & 0xffffffff) as u32);
                n >>= 32;
            }
        }
        self.init_by_array(&key);
    }

    fn genrand_u32(&mut self) -> u32 {
        const MATRIX_A: u32 = 0x9908b0df;
        const UPPER: u32 = 0x80000000;
        const LOWER: u32 = 0x7fffffff;
        if self.index >= 624 {
            for kk in 0..624 - 397 {
                let y = (self.mt[kk] & UPPER) | (self.mt[kk + 1] & LOWER);
                self.mt[kk] = self.mt[kk + 397] ^ (y >> 1) ^ if y & 1 == 1 { MATRIX_A } else { 0 };
            }
            for kk in 624 - 397..623 {
                let y = (self.mt[kk] & UPPER) | (self.mt[kk + 1] & LOWER);
                self.mt[kk] =
                    self.mt[kk + 397 - 624] ^ (y >> 1) ^ if y & 1 == 1 { MATRIX_A } else { 0 };
            }
            let y = (self.mt[623] & UPPER) | (self.mt[0] & LOWER);
            self.mt[623] = self.mt[396] ^ (y >> 1) ^ if y & 1 == 1 { MATRIX_A } else { 0 };
            self.index = 0;
        }
        let mut y = self.mt[self.index];
        self.index += 1;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c5680;
        y ^= (y << 15) & 0xefc60000;
        y ^= y >> 18;
        y
    }

    pub fn random(&mut self) -> f64 {
        let a = self.genrand_u32() >> 5;
        let b = self.genrand_u32() >> 6;
        (a as f64 * 67108864.0 + b as f64) * (1.0 / 9007199254740992.0)
    }

    fn getrandbits(&mut self, k: u32) -> u32 {
        if k == 0 {
            return 0;
        }
        if k <= 32 {
            self.genrand_u32() >> (32 - k)
        } else {
            panic!("getrandbits > 32 not needed");
        }
    }

    fn randbelow(&mut self, n: usize) -> usize {
        let k = if n == 0 {
            0
        } else {
            32 - (n as u32).leading_zeros()
        };
        let mut r = self.getrandbits(k);
        while (r as usize) >= n {
            r = self.getrandbits(k);
        }
        r as usize
    }

    pub fn choice<'a, T>(&mut self, seq: &'a [T]) -> &'a T {
        &seq[self.randbelow(seq.len())]
    }

    pub fn randrange(&mut self, start: usize, stop: usize) -> usize {
        start + self.randbelow(stop - start)
    }
}

fn typo(value: &str, rng: &mut PyRandom) -> String {
    if value.len() < 4 {
        return value.to_string();
    }
    let i = rng.randrange(1, value.len() - 1);
    if rng.random() < 0.5 {
        format!("{}{}", &value[..i], &value[i + 1..])
    } else {
        format!(
            "{}{}{}{}",
            &value[..i],
            &value[i + 1..i + 2],
            &value[i..i + 1],
            &value[i + 2..]
        )
    }
}

fn label(labels: &mut Vec<((String, String), bool)>, a: &str, b: &str, value: bool) {
    let pair = pair_key(a, b);
    if !labels.iter().any(|(p, _)| p == &pair) {
        labels.push((pair, value));
    }
}

pub fn generate(seed: u64, households: usize, tenant: &str) -> SyntheticDataset {
    let mut rng = PyRandom::new(seed);
    let mut people = Vec::new();
    let mut labels = Vec::new();
    let mut groups = Vec::new();
    let first = [
        "James",
        "Mary",
        "Robert",
        "Patricia",
        "Michael",
        "Linda",
        "William",
        "Elizabeth",
        "David",
        "Barbara",
        "Thomas",
        "Jessica",
        "Christopher",
        "Ashley",
        "Joseph",
        "Amanda",
    ];
    for index in 0..households {
        let family = (*rng.choice(&LAST)).to_string();
        let address_number = 100 + index * 3;
        let address = format!("{address_number} Cypress Road");
        let city = "Exampleton";
        let dob = NaiveDate::from_ymd_opt(
            1935 + (index % 55) as i32,
            1 + (index % 12) as u32,
            1 + (index % 24) as u32,
        )
        .unwrap();
        let twin = index % 6 == 0;
        let given = (*rng.choice(&first)).to_string();
        let prefix = format!("s{seed:08x}-{index:05}");
        let record_id = format!("{prefix}-a");
        let variant_id = format!("{prefix}-b");
        let mut base = Person::new(&record_id, &given, &family);
        base.tenant = tenant.into();
        base.source = "seeded-synthetic".into();
        base.date_of_birth = Some(dob);
        base.sex = if index % 2 == 1 {
            "F".into()
        } else {
            "M".into()
        };
        base.address = address.clone();
        base.city = city.into();
        base.region = "ZZ".into();
        base.postal_code = format!("{:05}", 10000 + index);
        base.identifier_type = Some("SYNTHETIC".into());
        base.identifier = Some(format!("SYN-{index:05}"));
        base.scenario = if matches!(index % 8, 0 | 4 | 6) {
            "typo_mutation".into()
        } else {
            "mutation".into()
        };
        let mut variant = base.clone();
        variant.record_id = variant_id.clone();
        variant.source = "seeded-synthetic-variant".into();
        variant.identifier = None;
        let mode = index % 8;
        if matches!(mode, 0 | 4 | 6) {
            variant.family_name = typo(&family, &mut rng);
        }
        if matches!(mode, 1 | 5) {
            variant.given_name = nick(&given).unwrap_or(&given).to_string();
            variant.scenario = "nickname_mutation".into();
        }
        if mode == 2 {
            let month = dob.format("%m").to_string().parse::<u32>().unwrap();
            let day = dob.format("%d").to_string().parse::<u32>().unwrap();
            variant.date_of_birth = NaiveDate::from_ymd_opt(
                dob.format("%Y").to_string().parse().unwrap(),
                day.min(12),
                month.min(12),
            );
            variant.scenario = "transposed_date".into();
        }
        if mode == 3 {
            variant.postal_code.clear();
            variant.address.clear();
            variant.scenario = "missing_address".into();
        }
        if mode == 7 {
            variant.date_of_birth = None;
            variant.sex.clear();
            variant.scenario = "missing_date_sex".into();
        }
        if mode == 4 {
            variant.given_name = typo(&given, &mut rng);
            variant.scenario = "typo_mutation".into();
        }
        people.push(base.clone());
        people.push(variant);
        groups.push(vec![record_id.clone(), variant_id.clone()]);
        label(&mut labels, &record_id, &variant_id, true);
        let mut members = vec![record_id.clone(), variant_id.clone()];
        if twin {
            let sibling_id = format!("{prefix}-ta");
            let sibling_variant_id = format!("{prefix}-tb");
            let mut sibling = base.clone();
            sibling.record_id = sibling_id.clone();
            sibling.given_name = nick(&given).unwrap_or("Alex").to_string();
            sibling.identifier = Some(format!("SYN-{index:05}-T"));
            sibling.scenario = "twin".into();
            let mut sibling_variant = sibling.clone();
            sibling_variant.record_id = sibling_variant_id.clone();
            sibling_variant.identifier = None;
            sibling_variant.family_name = typo(&family, &mut rng);
            sibling_variant.scenario = "twin".into();
            people.push(sibling);
            people.push(sibling_variant);
            groups.push(vec![sibling_id.clone(), sibling_variant_id.clone()]);
            label(&mut labels, &sibling_id, &sibling_variant_id, true);
            for (x, y) in [
                (&record_id, &sibling_id),
                (&record_id, &sibling_variant_id),
                (&variant_id, &sibling_id),
                (&variant_id, &sibling_variant_id),
            ] {
                label(&mut labels, x, y, false);
            }
            members.push(sibling_id);
            members.push(sibling_variant_id);
        }
        let control_id = format!("{prefix}-household");
        let mut control = Person::new(&control_id, &family, &family);
        control.tenant = tenant.into();
        control.source = "distinct-household".into();
        control.address = address;
        control.city = city.into();
        control.region = "ZZ".into();
        control.postal_code = format!("{:05}", 10000 + index);
        control.scenario = "unrelated_household".into();
        people.push(control);
        groups.push(vec![control_id.clone()]);
        for member in &members {
            label(&mut labels, member, &control_id, false);
        }
        if index >= 3 {
            // Python: previous = people[index - 2].record_id after this household is appended.
            label(
                &mut labels,
                &record_id,
                &people[index - 2].record_id.clone(),
                false,
            );
            label(
                &mut labels,
                &variant_id,
                &people[index - 2].record_id.clone(),
                false,
            );
        }
        if index % 3 == 0 {
            let other = format!("s{seed:08x}-{:05}-a", (index + 1) % households);
            label(&mut labels, &variant_id, &other, false);
        }
    }
    SyntheticDataset {
        people,
        labels,
        groups,
    }
}

pub fn generate_name_patterns(seed: u64, copies: usize) -> SyntheticDataset {
    let shapes: [(&str, (&str, &str), (&str, &str), bool); 6] = [
        (
            "unicode_forms",
            ("María", "De León"),
            ("Maria", "De-Leon"),
            true,
        ),
        (
            "token_boundary_hypothesis",
            ("María", "De León"),
            ("María De", "León"),
            true,
        ),
        (
            "order_hypothesis",
            ("Anne", "Morgan"),
            ("Morgan", "Anne"),
            true,
        ),
        (
            "alias_history",
            ("Elizabeth", "Martin"),
            ("Liz", "Martin"),
            true,
        ),
        (
            "unrelated_name_control",
            ("Sam", "Patel"),
            ("Taylor", "Patel"),
            false,
        ),
        (
            "distinct_shared_token_control",
            ("María", "De León"),
            ("María", "Lopez"),
            false,
        ),
    ];
    let mut people = Vec::new();
    let mut labels = Vec::new();
    let mut groups = Vec::new();
    for i in 0..copies {
        for (pattern, left, right, truth) in shapes {
            let key = format!("pattern-{seed}-{i}-{pattern}");
            let mut a = Person::new(format!("{key}-a"), left.0, left.1);
            a.source = "manufactured-name-test".into();
            a.scenario = pattern.into();
            a.date_of_birth = NaiveDate::from_ymd_opt(1950 + i as i32, 5, 2);
            a.address = format!("{i} Test Road");
            a.city = "Example".into();
            a.postal_code = (10000 + i).to_string();
            a.tenant = "pattern-eval".into();
            a.region = "ZZ".into();
            let mut b = Person::new(format!("{key}-b"), right.0, right.1);
            b.source = a.source.clone();
            b.scenario = a.scenario.clone();
            b.date_of_birth = a.date_of_birth;
            b.address = a.address.clone();
            b.city = a.city.clone();
            b.postal_code = a.postal_code.clone();
            b.tenant = a.tenant.clone();
            b.region = a.region.clone();
            people.push(a.clone());
            people.push(b.clone());
            labels.push((pair_key(&a.record_id, &b.record_id), truth));
            if truth {
                groups.push(vec![a.record_id.clone(), b.record_id.clone()]);
                let mut negative = Person::new(format!("{key}-distinct"), right.0, "Unrelated");
                negative.source = "distinct-control".into();
                negative.tenant = "pattern-eval".into();
                negative.scenario = "distinct_shared_token_control".into();
                negative.date_of_birth = NaiveDate::from_ymd_opt(2001 + i as i32, 2, 2);
                negative.city = "Elsewhere".into();
                negative.address = "Z Road".into();
                negative.postal_code = "99999".into();
                people.push(negative.clone());
                groups.push(vec![negative.record_id.clone()]);
                labels.push((pair_key(&a.record_id, &negative.record_id), false));
                labels.push((pair_key(&b.record_id, &negative.record_id), false));
            } else {
                groups.push(vec![a.record_id.clone()]);
                groups.push(vec![b.record_id.clone()]);
            }
        }
    }
    SyntheticDataset {
        people,
        labels,
        groups,
    }
}
