use super::*;
use std::{sync::mpsc, thread, time::Duration};

#[test]
fn one_blocked_bot_does_not_block_another_bots_save() {
    let parent = std::env::temp_dir().join(format!("t4-save-parallel-{}", std::process::id()));
    std::fs::create_dir(&parent).unwrap();
    for name in ["a", "b", "stage"] {
        std::fs::create_dir(parent.join(name)).unwrap();
    }
    for name in ["a", "b"] {
        std::fs::write(parent.join(name).join("file"), "old").unwrap();
    }
    let a = File::open(parent.join("a")).unwrap();
    let b = File::open(parent.join("b")).unwrap();
    let stage = File::open(parent.join("stage")).unwrap();
    let lock = crate::worktree_lock::for_tree(&a).unwrap();
    let held = lock.lock().unwrap();
    let (a_sender, a_receiver) = mpsc::channel();
    let stage_a = stage.try_clone().unwrap();
    let first = thread::spawn(move || a_sender.send(save(&a, &stage_a, "file", "old", "first")));
    let (b_sender, b_receiver) = mpsc::channel();
    let second = thread::spawn(move || b_sender.send(save(&b, &stage, "file", "old", "second")));
    let blocked = a_receiver.recv_timeout(Duration::from_millis(100)).is_err();
    let peer = b_receiver.recv_timeout(Duration::from_secs(3));
    drop(held);
    first.join().unwrap().unwrap();
    second.join().unwrap().unwrap();
    assert!(blocked && peer.unwrap().unwrap());
    assert!(
        a_receiver
            .recv_timeout(Duration::from_secs(3))
            .unwrap()
            .unwrap()
    );
    std::fs::remove_dir_all(parent).unwrap();
}
