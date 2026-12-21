//! Copies the source ledger's root markers for [start, end] into an isolated fixture ledger
//! that already holds the shreds (from `agave-ledger-tool blockstore copy`), and records the
//! source validator's bank hash for every root. The source is opened read-only.
use {
    solana_ledger::{
        blockstore::Blockstore,
        blockstore_options::{AccessType, BlockstoreOptions},
    },
    std::{env, fs::File, path::Path},
};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = env::args().collect();
    let [_, source, target, start, end, out] = args.as_slice() else {
        return Err("usage: copy_replay_roots SOURCE TARGET START END OUT_JSON".into());
    };
    let (start, end): (u64, u64) = (start.parse()?, end.parse()?);
    let source = Blockstore::open_with_options(
        Path::new(source),
        BlockstoreOptions { access_type: AccessType::ReadOnly, ..Default::default() },
    )?;
    let roots: Vec<_> = source
        .rooted_slot_iterator(start)?
        .take_while(|slot| *slot <= end)
        .collect();
    assert_eq!(roots.first(), Some(&start), "start is not a source root");
    assert_eq!(roots.last(), Some(&end), "end is not a source root");
    let hashes: Vec<_> = roots
        .iter()
        .map(|slot| (*slot, source.get_bank_hash(*slot).map(|hash| hash.to_string())))
        .collect();
    drop(source);
    let target = Blockstore::open_with_options(
        Path::new(target),
        BlockstoreOptions { access_type: AccessType::PrimaryForMaintenance, ..Default::default() },
    )?;
    for slot in &roots[1..] {
        let meta = target.meta(*slot)?.unwrap_or_else(|| panic!("slot {slot} missing in fixture"));
        assert!(meta.is_full(), "slot {slot} is not full in fixture");
    }
    target.set_roots(roots.iter())?;
    serde_json::to_writer_pretty(File::create(out)?, &hashes)?;
    println!("Copied {} source roots into the fixture ledger", roots.len());
    Ok(())
}
