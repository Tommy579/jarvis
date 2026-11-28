/// Module performant Jarvis Core en Rust
/// Fournit des utilitaires optimisés pour le traitement intensif et l'asynchronisme.

use std::sync::atomic::{AtomicU64, Ordering};

static OPERATION_COUNT: AtomicU64 = AtomicU64::new(0);

/// Incrémente et retourne le nombre d'opérations exécutées par le module Rust.
#[no_mangle]
pub extern "C" fn increment_operations() -> u64 {
    OPERATION_COUNT.fetch_add(1, Ordering::SeqCst)
}

/// Retourne le nombre total d'opérations enregistrées.
#[no_mangle]
pub extern "C" fn get_operation_count() -> u64 {
    OPERATION_COUNT.load(Ordering::SeqCst)
}

/// Fonction de calcul haute performance (somme parallèle ou vectorisée simulée).
pub fn fast_compute(data: &[u64]) -> u64 {
    increment_operations();
    data.iter().fold(0, |acc, &x| acc.wrapping_add(x))
}

/// Point d'entrée FFI C pour `fast_compute`.
///
/// # Safety
/// `ptr` doit pointer vers un tableau valide d'au moins `len` éléments `u64` (ou être nul si `len == 0`).
#[no_mangle]
pub unsafe extern "C" fn jarvis_fast_compute(ptr: *const u64, len: usize) -> u64 {
    if ptr.is_null() || len == 0 {
        increment_operations();
        return 0;
    }
    let slice = std::slice::from_raw_parts(ptr, len);
    fast_compute(slice)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_compute() {
        let data = vec![1, 2, 3, 4, 5];
        assert_eq!(fast_compute(&data), 15);
        assert!(get_operation_count() > 0);
    }
}
