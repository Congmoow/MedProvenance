use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fmt,
    io::{self, BufRead},
};

// A separate visitor preserves duplicate-key rejection instead of silently
// accepting serde_json::Value's last-key-wins behaviour.
struct Strict(Value);
impl<'de> Deserialize<'de> for Strict {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct V;
        impl<'de> Visitor<'de> for V {
            type Value = Strict;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("restricted JSON")
            }
            fn visit_unit<E: de::Error>(self) -> Result<Strict, E> {
                Ok(Strict(Value::Null))
            }
            fn visit_bool<E: de::Error>(self, v: bool) -> Result<Strict, E> {
                Ok(Strict(json!(v)))
            }
            fn visit_i64<E: de::Error>(self, v: i64) -> Result<Strict, E> {
                if v.unsigned_abs() > 9007199254740991 {
                    Err(E::custom("unsafe"))
                } else {
                    Ok(Strict(json!(v)))
                }
            }
            fn visit_u64<E: de::Error>(self, v: u64) -> Result<Strict, E> {
                if v > 9007199254740991 {
                    Err(E::custom("unsafe"))
                } else {
                    Ok(Strict(json!(v)))
                }
            }
            fn visit_f64<E: de::Error>(self, _: f64) -> Result<Strict, E> {
                Err(E::custom("float"))
            }
            fn visit_str<E: de::Error>(self, v: &str) -> Result<Strict, E> {
                Ok(Strict(json!(v)))
            }
            fn visit_string<E: de::Error>(self, v: String) -> Result<Strict, E> {
                Ok(Strict(json!(v)))
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut a: A) -> Result<Strict, A::Error> {
                let mut out = vec![];
                while let Some(Strict(v)) = a.next_element()? {
                    out.push(v);
                }
                Ok(Strict(Value::Array(out)))
            }
            fn visit_map<A: MapAccess<'de>>(self, mut a: A) -> Result<Strict, A::Error> {
                let mut out = serde_json::Map::new();
                while let Some((k, Strict(v))) = a.next_entry::<String, Strict>()? {
                    if out.insert(k, v).is_some() {
                        return Err(de::Error::custom("duplicate"));
                    }
                }
                Ok(Strict(Value::Object(out)))
            }
        }
        d.deserialize_any(V)
    }
}
fn canonical(v: &Value) -> String {
    match v {
        Value::Array(a) => format!(
            "[{}]",
            a.iter().map(canonical).collect::<Vec<_>>().join(",")
        ),
        Value::Object(m) => {
            let mut keys = m.keys().collect::<Vec<_>>();
            keys.sort_by(|a, b| a.encode_utf16().cmp(b.encode_utf16()));
            format!(
                "{{{}}}",
                keys.iter()
                    .map(|k| format!(
                        "{}:{}",
                        serde_json::to_string(k).unwrap(),
                        canonical(&m[*k])
                    ))
                    .collect::<Vec<_>>()
                    .join(",")
            )
        }
        _ => serde_json::to_string(v).unwrap(),
    }
}
fn hex(b: &[u8]) -> String {
    b.iter().map(|v| format!("{v:02x}")).collect()
}
fn hash(b: &[u8]) -> Vec<u8> {
    Sha256::digest(b).to_vec()
}
fn execute(r: Value) -> Result<Value, String> {
    let Strict(v) =
        serde_json::from_str(r["json"].as_str().ok_or("json")?).map_err(|e| e.to_string())?;
    if r["op"] == "canonical" {
        let raw = canonical(&v).into_bytes();
        return Ok(json!({"hex":hex(&raw),"sha256":hex(&hash(&raw))}));
    }
    if r["op"] != "merkle" {
        return Err("op".into());
    }
    let mut entries = v.as_array().ok_or("array")?.iter().collect::<Vec<_>>();
    if entries.iter().any(|e| e["object_id"].as_str().is_none()) {
        return Err("id".into());
    }
    entries.sort_by_key(|e| e["object_id"].as_str().unwrap());
    if entries
        .windows(2)
        .any(|w| w[0]["object_id"] == w[1]["object_id"])
    {
        return Err("duplicate".into());
    }
    let mut level = entries
        .iter()
        .map(|e| {
            let mut b = vec![0];
            b.extend(canonical(e).as_bytes());
            hash(&b)
        })
        .collect::<Vec<_>>();
    if level.is_empty() {
        return Ok(json!({"root":hex(&hash(b"\x02MVM-MERKLE-V1-EMPTY"))}));
    }
    while level.len() > 1 {
        if level.len() % 2 == 1 {
            level.push(level.last().unwrap().clone());
        }
        level = level
            .chunks(2)
            .map(|p| {
                let mut b = vec![1];
                b.extend(&p[0]);
                b.extend(&p[1]);
                hash(&b)
            })
            .collect();
    }
    Ok(json!({"root":hex(&level[0])}))
}
fn main() {
    for line in io::stdin().lock().lines() {
        let result = line
            .ok()
            .and_then(|l| serde_json::from_str(&l).ok())
            .and_then(|r| execute(r).ok())
            .unwrap_or(json!({"error":"REJECTED"}));
        println!("{result}");
    }
}
