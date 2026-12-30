//! Shared contracts for the Windows client.

pub const VERSION: &str = concat!("v", env!("CARGO_PKG_VERSION"));

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn migration_targets_v3() {
        assert_eq!(VERSION, "v3.0.0");
    }
}
