use csegraph_native::discover;
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);

struct Repo(PathBuf);

impl Repo {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "csegraph-native-test-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        assert!(Command::new("git")
            .arg("init")
            .arg("-q")
            .arg(&path)
            .status()
            .unwrap()
            .success());
        Self(path)
    }
}

impl Drop for Repo {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn discovers_tracked_and_untracked_sources_but_respects_gitignore() {
    let repo = Repo::new();
    fs::write(repo.0.join(".gitignore"), "ignored.py\n").unwrap();
    fs::write(repo.0.join("tracked.py"), "def tracked(): pass\n").unwrap();
    fs::write(repo.0.join("new.ts"), "export const value = 1;\n").unwrap();
    fs::write(repo.0.join("ignored.py"), "SECRET = 1\n").unwrap();
    assert!(Command::new("git")
        .current_dir(&repo.0)
        .args(["add", "tracked.py"])
        .status()
        .unwrap()
        .success());
    assert_eq!(
        discover(&repo.0).unwrap(),
        vec![PathBuf::from("new.ts"), PathBuf::from("tracked.py")]
    );
}

#[test]
fn csegraph_ignore_excludes_untracked_and_tracked_sources() {
    let repo = Repo::new();
    fs::write(repo.0.join(".csegraphignore"), "secret.py\n").unwrap();
    fs::write(repo.0.join("secret.py"), "secret = 1\n").unwrap();
    fs::write(repo.0.join("keep.py"), "keep = 1\n").unwrap();
    assert!(Command::new("git")
        .current_dir(&repo.0)
        .args(["add", "secret.py"])
        .status()
        .unwrap()
        .success());
    assert_eq!(discover(&repo.0).unwrap(), vec![PathBuf::from("keep.py")]);
}

#[test]
fn discovers_unignored_files_outside_git() {
    let repo = Repo::new();
    fs::remove_dir_all(repo.0.join(".git")).unwrap();
    fs::write(repo.0.join(".csegraphignore"), "secret.py\n").unwrap();
    fs::write(repo.0.join("secret.py"), "secret = 1\n").unwrap();
    fs::write(repo.0.join("keep.py"), "keep = 1\n").unwrap();
    assert_eq!(discover(&repo.0).unwrap(), vec![PathBuf::from("keep.py")]);
}

#[test]
fn includes_safe_gitignored_files_without_exposing_secrets() {
    let repo = Repo::new();
    fs::write(repo.0.join(".gitignore"), "*.py\n.env\n").unwrap();
    fs::write(repo.0.join(".csegraphinclude"), "local.py\n.env\n").unwrap();
    fs::write(repo.0.join("local.py"), "value = 1\n").unwrap();
    fs::write(repo.0.join(".env"), "secret=1\n").unwrap();
    assert_eq!(discover(&repo.0).unwrap(), vec![PathBuf::from("local.py")]);
}

#[test]
fn include_globs_match_safe_files_and_exclude_credentials() {
    let repo = Repo::new();
    fs::create_dir(repo.0.join("hidden")).unwrap();
    fs::write(repo.0.join(".gitignore"), "hidden/\n").unwrap();
    fs::write(repo.0.join(".csegraphinclude"), "hidden/**\n").unwrap();
    fs::write(repo.0.join("hidden/keep.py"), "x = 1\n").unwrap();
    fs::write(repo.0.join("hidden/.env.py"), "secret = 1\n").unwrap();
    assert_eq!(
        discover(&repo.0).unwrap(),
        vec![PathBuf::from("hidden/keep.py")]
    );
}

#[test]
fn discovers_tracked_submodule_sources() {
    let library = Repo::new();
    fs::write(library.0.join("module.py"), "def library(): pass\n").unwrap();
    assert!(Command::new("git")
        .current_dir(&library.0)
        .args(["add", "module.py"])
        .status()
        .unwrap()
        .success());
    assert!(Command::new("git")
        .current_dir(&library.0)
        .args([
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "initial"
        ])
        .status()
        .unwrap()
        .success());
    let repo = Repo::new();
    assert!(Command::new("git")
        .current_dir(&repo.0)
        .args([
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "add",
            "-q",
            library.0.to_str().unwrap(),
            "lib"
        ])
        .status()
        .unwrap()
        .success());
    assert!(discover(&repo.0)
        .unwrap()
        .contains(&PathBuf::from("lib/module.py")));
}
