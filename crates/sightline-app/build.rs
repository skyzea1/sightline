use std::{env, fs, path::PathBuf};
fn main() {
    slint_build::compile("ui/sightline.slint").unwrap();
    println!("cargo:rerun-if-changed=../../skills");
    println!("cargo:rerun-if-changed=../../sightline/sightline.ico");
    let mut files: Vec<_> = fs::read_dir("../../skills")
        .unwrap()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.to_string_lossy().ends_with(".game.json"))
        .collect();
    files.sort();
    let mut out = String::from("pub const SKILLS:&[&str]=&[\n");
    for path in files {
        out.push_str(&format!(
            "include_str!(concat!(env!(\"CARGO_MANIFEST_DIR\"),\"/../../skills/{}\")),\n",
            path.file_name().unwrap().to_str().unwrap()
        ));
    }
    out.push_str("];\n");
    fs::write(
        PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("skills.rs"),
        out,
    )
    .unwrap();
    if env::var("CARGO_CFG_TARGET_OS").unwrap() == "windows" {
        winresource::WindowsResource::new()
            .set_icon("../../sightline/sightline.ico")
            .set("FileDescription", "Sightline")
            .set("ProductName", "Sightline")
            .compile()
            .unwrap();
    }
}
