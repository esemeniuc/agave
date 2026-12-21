//! Cost of storing accounts in the write cache through `Accounts::store_accounts`.
//!
//! usage: bench_write_cache <rewards|commit|none> <batch> <threads> <slots>
//!            [accounts_per_slot=1206] [warmup_slots=200] [live_banks=32]
//!
//! - `rewards` stores `(Slot, &[(Pubkey, AccountSharedData)])`, as the vote-reward path does.
//! - `commit` stores `(Slot, &[(&Pubkey, &AccountSharedData)])`, as transaction commits do.
//! - `none` runs the same loop without storing, to subtract harness cost.
//!
//! Each slot is a new bank. Its `accounts_per_slot` accounts are split evenly across `threads`,
//! and each thread stores its share in calls of `batch` accounts. The bank `live_banks` slots
//! back is removed from the cache after each slot, outside the measured region.
//!
//! With PERF_CTL_FD and PERF_ACK_FD set (`perf stat -D -1 --control fd:CTL,ACK`), counters run
//! only while a slot's stores run.

use {
    solana_account::AccountSharedData,
    solana_accounts_db::{
        accounts::Accounts, accounts_db::AccountsDb, ancestors::Ancestors, bank_id::BankId,
    },
    solana_pubkey::Pubkey,
    std::{
        env,
        fs::File,
        io::{Read, Write},
        os::fd::FromRawFd,
        sync::{
            Arc, Barrier,
            atomic::{AtomicU64, Ordering},
        },
        thread,
        time::Instant,
    },
};

#[cfg(not(any(target_env = "msvc", target_os = "freebsd")))]
#[global_allocator]
static GLOBAL: jemallocator::Jemalloc = jemallocator::Jemalloc;

const DONE: u64 = u64::MAX;

#[derive(Clone, Copy, PartialEq)]
enum Shape {
    Rewards,
    Commit,
    None,
}

struct PerfControl {
    ctl: File,
    ack: File,
}

impl PerfControl {
    fn from_env() -> Option<Self> {
        let fd = |name| env::var(name).ok().map(|v| v.parse::<i32>().unwrap());
        let (ctl, ack) = (fd("PERF_CTL_FD")?, fd("PERF_ACK_FD")?);
        // SAFETY: the fds are inherited from the shell that started perf, which keeps them open.
        unsafe {
            Some(Self {
                ctl: File::from_raw_fd(ctl),
                ack: File::from_raw_fd(ack),
            })
        }
    }

    fn send(&mut self, cmd: &str) {
        self.ctl.write_all(cmd.as_bytes()).unwrap();
        // perf answers "ack\n" plus its NUL terminator.
        let mut ack = [0u8; 5];
        self.ack.read_exact(&mut ack).unwrap();
        assert_eq!(&ack[..4], b"ack\n");
    }
}

fn store_share(
    accounts: &Accounts,
    shape: Shape,
    batch: usize,
    slot: u64,
    owned: &[(Pubkey, AccountSharedData)],
    refs: &[(&Pubkey, &AccountSharedData)],
    ancestors: &Ancestors,
) {
    let bank_id = BankId::new(slot);
    match shape {
        Shape::Rewards => owned
            .chunks(batch)
            .for_each(|chunk| accounts.store_accounts((slot, chunk), bank_id, None, ancestors)),
        Shape::Commit => refs
            .chunks(batch)
            .for_each(|chunk| accounts.store_accounts((slot, chunk), bank_id, None, ancestors)),
        Shape::None => {}
    }
}

fn main() {
    let args: Vec<String> = env::args().skip(1).filter(|a| a != "--bench").collect();
    let arg = |i: usize, default: Option<usize>| -> usize {
        args.get(i)
            .map(|v| v.parse().unwrap())
            .or(default)
            .unwrap_or_else(|| panic!("missing argument {i}; see the usage in the source"))
    };
    let shape = match args.first().map(String::as_str) {
        Some("rewards") => Shape::Rewards,
        Some("commit") => Shape::Commit,
        Some("none") => Shape::None,
        _ => panic!("first argument must be rewards, commit or none"),
    };
    let batch = arg(1, None);
    let threads = arg(2, None);
    let slots = arg(3, None) as u64;
    let accounts_per_slot = arg(4, Some(1206));
    let warmup = arg(5, Some(200)) as u64;
    let live_banks = arg(6, Some(32)) as u64;
    assert!(batch > 0 && threads > 0 && accounts_per_slot % threads == 0);

    // Vote accounts are 3,762 bytes; most accounts a transaction writes are token-sized.
    let data_len = if shape == Shape::Rewards { 3762 } else { 165 };
    let owner = Pubkey::new_unique();
    let owned: Vec<(Pubkey, AccountSharedData)> = (0..accounts_per_slot)
        .map(|_| {
            (
                Pubkey::new_unique(),
                AccountSharedData::new(1_000_000, data_len, &owner),
            )
        })
        .collect();
    let refs: Vec<(&Pubkey, &AccountSharedData)> = owned.iter().map(|(k, a)| (k, a)).collect();
    let share = accounts_per_slot / threads;

    let db = Arc::new(AccountsDb::default_for_tests());
    let accounts = Accounts::new(Arc::clone(&db));
    let ancestors = Ancestors::default();
    let mut perf = PerfControl::from_env();

    let current_slot = AtomicU64::new(0);
    let start = Barrier::new(threads + 1);
    let end = Barrier::new(threads + 1);
    let mut measured_ns = 0u128;

    thread::scope(|scope| {
        if threads > 1 {
            for t in 0..threads {
                let (owned, refs) = (
                    &owned[t * share..(t + 1) * share],
                    &refs[t * share..(t + 1) * share],
                );
                let (accounts, ancestors, current_slot, start, end) =
                    (&accounts, &ancestors, &current_slot, &start, &end);
                scope.spawn(move || {
                    loop {
                        start.wait();
                        let slot = current_slot.load(Ordering::Acquire);
                        if slot == DONE {
                            break;
                        }
                        store_share(accounts, shape, batch, slot, owned, refs, ancestors);
                        end.wait();
                    }
                });
            }
        }

        for slot in 1..=warmup + slots {
            let measured = slot > warmup;
            current_slot.store(slot, Ordering::Release);
            if measured && let Some(perf) = perf.as_mut() {
                perf.send("enable");
            }
            let t0 = Instant::now();
            if threads > 1 {
                start.wait();
                end.wait();
            } else {
                store_share(
                    &accounts, shape, batch, slot, &owned, &refs, &ancestors,
                );
            }
            let elapsed = t0.elapsed();
            if measured {
                if let Some(perf) = perf.as_mut() {
                    perf.send("disable");
                }
                measured_ns += elapsed.as_nanos();
            }
            if slot > live_banks {
                let _ = db.accounts_cache.remove_bank(BankId::new(slot - live_banks));
            }
        }

        if threads > 1 {
            current_slot.store(DONE, Ordering::Release);
            start.wait();
        }
    });

    // Every account must be in the last bank's cache, or in none of them for `none`.
    let last = warmup + slots;
    for (pubkey, _) in &owned {
        let found = db
            .accounts_cache
            .load(BankId::new(last), pubkey)
            .map(|(_, slot)| slot);
        assert_eq!(found, (shape != Shape::None).then_some(last));
    }
    let stored = slots * accounts_per_slot as u64;
    let shape_name = args[0].as_str();
    println!(
        "{{\"shape\":\"{shape_name}\",\"batch\":{batch},\"threads\":{threads},\"slots\":{slots},\
         \"accounts_per_slot\":{accounts_per_slot},\"accounts\":{stored},\"ns\":{measured_ns},\
         \"ns_per_account\":{:.3}}}",
        measured_ns as f64 / stored as f64
    );
}
