use csegraph_native::extract_symbols;

#[test]
fn extracts_python_and_typescript_functions_with_source_lines() {
    let python = extract_symbols("a.py", "def greet(name):\n    return name\n").unwrap();
    assert_eq!(python[0].name, "greet");
    assert_eq!((python[0].start_line, python[0].end_line), (1, 2));
    let typescript = extract_symbols(
        "a.ts",
        "export function greet(name: string) { return name; }\n",
    )
    .unwrap();
    assert_eq!(typescript[0].name, "greet");
}

#[test]
fn rejects_broken_or_unsupported_source() {
    assert!(extract_symbols("a.py", "def broken(:\n").is_err());
    assert!(extract_symbols("a.rs", "fn main() {}\n").is_err());
}

#[test]
fn extracts_typescript_arrow_functions_and_nested_classes() {
    let symbols = extract_symbols("module.ts", "export const greet = (name: string) => name;\nclass Outer { method() { return greet('x'); } }\n").unwrap();
    let names: Vec<_> = symbols.iter().map(|symbol| symbol.name.as_str()).collect();
    assert!(names.contains(&"greet"));
    assert!(names.contains(&"Outer"));
    assert!(names.contains(&"method"));
}

#[test]
fn records_class_method_kind_and_qualified_name() {
    let symbols = extract_symbols(
        "models.py",
        "class Account:\n    def save(self):\n        pass\n",
    )
    .unwrap();
    let class = symbols
        .iter()
        .find(|symbol| symbol.name == "Account")
        .unwrap();
    let method = symbols.iter().find(|symbol| symbol.name == "save").unwrap();
    assert_eq!(
        (class.kind.as_str(), class.qualified_name.as_str()),
        ("class", "Account")
    );
    assert_eq!(
        (method.kind.as_str(), method.qualified_name.as_str()),
        ("method", "Account.save")
    );
}
