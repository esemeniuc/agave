// Same global allocator as agave-validator.
#[global_allocator]
static GLOBAL: jemallocator::Jemalloc = jemallocator::Jemalloc;

use {
    bencher::{Bencher, benchmark_group, benchmark_main},
    rand::{Rng, SeedableRng, prelude::IndexedRandom as _},
    rand_chacha::ChaCha8Rng,
    solana_clock::Slot,
    solana_cluster_type::ClusterType,
    solana_gossip::contact_info::ContactInfo,
    solana_hash::Hash,
    solana_keypair::Keypair,
    solana_ledger::shred::{ProcessShredsStats, ShredId, Shredder},
    solana_net_utils::SocketAddrSpace,
    solana_turbine::{
        cluster_nodes::{ClusterNodes, make_test_cluster, new_cluster_nodes},
        retransmit_stage::RetransmitStage,
    },
    std::{hint::black_box, sync::Once},
};

// Returns the test cluster and a summary of this node's stake.
fn make_cluster_nodes<R: Rng>(
    rng: &mut R,
    unstaked_ratio: Option<(u32, u32)>,
) -> (Vec<ContactInfo>, ClusterNodes<RetransmitStage>, String) {
    let (nodes, stakes, cluster_info) = make_test_cluster(rng, 5_000, unstaked_ratio);
    let my_stake = stakes.get(nodes[0].pubkey()).copied().unwrap_or_default();
    let num_above = stakes.values().filter(|&&s| s > my_stake).count();
    let num_staked = stakes.values().filter(|&&s| s > 0).count();
    let summary =
        format!("self stake {my_stake}, {num_above} nodes with more stake, {num_staked} staked");
    let cluster_nodes =
        new_cluster_nodes::<RetransmitStage>(&cluster_info, ClusterType::Development, &stakes);
    (nodes, cluster_nodes, summary)
}

#[allow(clippy::arithmetic_side_effects)]
fn make_shred_ids(slot: Slot) -> Vec<ShredId> {
    let keypair = Keypair::new();
    let mut stats = ProcessShredsStats::default();
    let parent_slot = if slot > 0 { slot - 1 } else { 0 };
    let shredder = Shredder::new(slot, parent_slot, 0, 0).unwrap();
    shredder
        .make_merkle_shreds_from_entries(
            &keypair,
            &[],             // entries
            true,            // is_last_in_slot
            Hash::default(), // chained_merkle_root
            0,               // next_shred_index
            0,               // next_code_index
            &mut stats,
        )
        .into_iter()
        .map(|shred| shred.id())
        .collect()
}

// bencher calls each bench function many times, so `log` prints the setup only once.
#[allow(clippy::arithmetic_side_effects)]
fn get_retransmit_peers_deterministic_wrapper(
    b: &mut Bencher,
    unstaked_ratio: Option<(u32, u32)>,
    log: &Once,
) {
    let seed: u64 = std::env::var("BENCH_SEED").map_or(1, |s| s.parse().unwrap());
    let mut rng = ChaCha8Rng::seed_from_u64(seed);
    let (nodes, cluster_nodes, summary) = make_cluster_nodes(&mut rng, unstaked_ratio);
    let slot_leader = *nodes[1..].choose(&mut rng).unwrap().pubkey();
    let slot = rng.random::<u64>() >> 1;
    let ids: Vec<_> = (0..16).flat_map(|k| make_shred_ids(slot + k)).collect();
    log.call_once(|| {
        let mut root_distances = [0usize; 4];
        for id in &ids {
            let (root_distance, _) = cluster_nodes
                .get_retransmit_addrs(&slot_leader, id, 200, &SocketAddrSpace::Unspecified)
                .unwrap();
            root_distances[usize::from(root_distance).min(3)] += 1;
        }
        eprintln!(
            "seed {seed}: {summary}; {} shreds per iteration, root distance histogram \
             {root_distances:?}",
            ids.len()
        );
    });
    b.iter(|| {
        for id in &ids {
            let _ = black_box(cluster_nodes.get_retransmit_addrs(
                &slot_leader,
                id,
                200, // fanout
                &SocketAddrSpace::Unspecified,
            ));
        }
    });
}

fn bench_get_retransmit_peers_deterministic_unstaked_ratio_1_2(b: &mut Bencher) {
    static LOG: Once = Once::new();
    get_retransmit_peers_deterministic_wrapper(b, Some((1, 2)), &LOG);
}

fn bench_get_retransmit_peers_deterministic_unstaked_ratio_1_32(b: &mut Bencher) {
    static LOG: Once = Once::new();
    get_retransmit_peers_deterministic_wrapper(b, Some((1, 32)), &LOG);
}

benchmark_group!(
    benches,
    bench_get_retransmit_peers_deterministic_unstaked_ratio_1_2,
    bench_get_retransmit_peers_deterministic_unstaked_ratio_1_32
);
benchmark_main!(benches);
