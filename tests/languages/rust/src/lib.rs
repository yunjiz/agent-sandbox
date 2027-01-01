pub fn size(text: &str) -> usize { serde_json::from_str::<Vec<serde_json::Value>>(text).map_or(0, |v| v.len()) }
