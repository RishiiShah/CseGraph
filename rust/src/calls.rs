use crate::parse_tree;
use std::collections::HashSet;
use std::io;
use tree_sitter::Node;

#[derive(Debug)]
pub(crate) struct Call {
    pub(crate) source_line: usize,
    pub(crate) callee: String,
}

fn is_function(node: Node<'_>) -> bool {
    matches!(
        node.kind(),
        "function_definition" | "function_declaration" | "method_definition"
    )
}

fn identifiers(node: Node<'_>, source: &str, names: &mut HashSet<String>) {
    if node.kind() == "identifier" {
        if let Ok(name) = node.utf8_text(source.as_bytes()) {
            names.insert(name.to_owned());
        }
    }
    let mut cursor = node.walk();
    for child in node.named_children(&mut cursor) {
        identifiers(child, source, names);
    }
}

fn bindings(node: Node<'_>, source: &str, names: &mut HashSet<String>) {
    if is_function(node) || matches!(node.kind(), "class_definition" | "class_declaration") {
        if let Some(name) = node.child_by_field_name("name") {
            identifiers(name, source, names);
        }
        return;
    }
    if matches!(
        node.kind(),
        "assignment"
            | "augmented_assignment"
            | "named_expression"
            | "for_statement"
            | "for_in_statement"
    ) {
        if let Some(left) = node
            .child_by_field_name("left")
            .or_else(|| node.child_by_field_name("name"))
        {
            identifiers(left, source, names);
        }
    }
    if node.kind() == "variable_declarator" {
        if let Some(name) = node.child_by_field_name("name") {
            identifiers(name, source, names);
        }
    }
    if matches!(node.kind(), "import_statement" | "import_from_statement") {
        identifiers(node, source, names);
    }
    let mut cursor = node.walk();
    for child in node.named_children(&mut cursor) {
        bindings(child, source, names);
    }
}

fn calls_in(
    node: Node<'_>,
    source: &str,
    source_line: usize,
    bound: &HashSet<String>,
    calls: &mut Vec<Call>,
) {
    if is_function(node)
        || matches!(
            node.kind(),
            "lambda"
                | "arrow_function"
                | "function_expression"
                | "class_definition"
                | "class_declaration"
        )
    {
        return;
    }
    if matches!(node.kind(), "call" | "call_expression") {
        if let Some(function) = node
            .child_by_field_name("function")
            .filter(|function| function.kind() == "identifier")
        {
            if let Ok(name) = function.utf8_text(source.as_bytes()) {
                if !bound.contains(name) {
                    calls.push(Call {
                        source_line,
                        callee: name.to_owned(),
                    });
                }
            }
        }
    }
    let mut cursor = node.walk();
    for child in node.named_children(&mut cursor) {
        calls_in(child, source, source_line, bound, calls);
    }
}

fn functions(node: Node<'_>, source: &str, module_bound: &HashSet<String>, calls: &mut Vec<Call>) {
    if is_function(node) {
        let mut bound = module_bound.clone();
        if let Some(parameters) = node.child_by_field_name("parameters") {
            identifiers(parameters, source, &mut bound);
        }
        if let Some(body) = node.child_by_field_name("body") {
            bindings(body, source, &mut bound);
            calls_in(body, source, node.start_position().row + 1, &bound, calls);
        }
    }
    let mut cursor = node.walk();
    for child in node.named_children(&mut cursor) {
        functions(child, source, module_bound, calls);
    }
}

fn named_imports(node: Node<'_>, source: &str, names: &mut HashSet<String>) {
    if node.kind() == "import_specifier" {
        if let Some(local) = node
            .child_by_field_name("alias")
            .or_else(|| node.child_by_field_name("name"))
        {
            if let Ok(name) = local.utf8_text(source.as_bytes()) {
                names.insert(name.to_owned());
            }
        }
        return;
    }
    let mut cursor = node.walk();
    for child in node.named_children(&mut cursor) {
        named_imports(child, source, names);
    }
}

fn module_bindings(root: Node<'_>, path: &str, source: &str) -> Option<HashSet<String>> {
    let mut module_bound = HashSet::new();
    let mut cursor = root.walk();
    for child in root.named_children(&mut cursor) {
        if child.kind() == "import_from_statement" {
            let mut children = child.walk();
            if child
                .named_children(&mut children)
                .any(|node| node.kind() == "wildcard_import")
            {
                return None;
            }
        }
        if child.kind() == "import_statement" && !path.ends_with(".py") {
            let mut imported = HashSet::new();
            let mut named = HashSet::new();
            bindings(child, source, &mut imported);
            named_imports(child, source, &mut named);
            module_bound.extend(imported.difference(&named).cloned());
            continue;
        }
        if child.kind() != "import_from_statement"
            && !is_function(child)
            && !matches!(child.kind(), "class_definition" | "class_declaration")
        {
            bindings(child, source, &mut module_bound);
        }
    }
    Some(module_bound)
}

pub(crate) fn extract_calls(path: &str, source: &str) -> io::Result<Vec<Call>> {
    let tree = parse_tree(path, source)?;
    let root = tree.root_node();
    let Some(module_bound) = module_bindings(root, path, source) else {
        return Ok(Vec::new());
    };
    let mut calls = Vec::new();
    functions(root, source, &module_bound, &mut calls);
    receiver_calls(root, path, source, &module_bound, &mut calls);
    Ok(calls)
}

fn receiver_is_safe(node: Node<'_>, source: &str, receiver: &str) -> bool {
    if is_function(node)
        || matches!(
            node.kind(),
            "lambda"
                | "arrow_function"
                | "function_expression"
                | "class_definition"
                | "class_declaration"
        )
    {
        return false;
    }
    if (receiver == "self"
        && node.kind() == "identifier"
        && node.utf8_text(source.as_bytes()).ok() == Some(receiver))
        || (receiver == "this" && node.kind() == "this")
    {
        let Some(attribute) = node.parent() else {
            return false;
        };
        let Some(call) = attribute.parent() else {
            return false;
        };
        return matches!(attribute.kind(), "attribute" | "member_expression")
            && attribute
                .child_by_field_name("object")
                .is_some_and(|object| object.id() == node.id())
            && matches!(call.kind(), "call" | "call_expression")
            && call
                .child_by_field_name("function")
                .is_some_and(|function| function.id() == attribute.id());
    }
    let mut cursor = node.walk();
    let safe = node
        .named_children(&mut cursor)
        .all(|child| receiver_is_safe(child, source, receiver));
    safe
}

fn method_is_plain(node: Node<'_>, source: &str, python: bool) -> bool {
    let Some(name) = node.child_by_field_name("name") else {
        return false;
    };
    if !matches!(name.kind(), "identifier" | "property_identifier") {
        return false;
    }
    if python {
        return node.kind() == "function_definition"
            && node
                .child_by_field_name("parameters")
                .and_then(|params| params.named_child(0))
                .is_some_and(|first| {
                    first.kind() == "identifier"
                        && first.utf8_text(source.as_bytes()).ok() == Some("self")
                });
    }
    if node.kind() != "method_definition" {
        return false;
    }
    let mut cursor = node.walk();
    let plain = !node
        .children(&mut cursor)
        .any(|child| matches!(child.kind(), "static" | "get" | "set" | "decorator"));
    plain
}

fn receiver_calls(
    root: Node<'_>,
    path: &str,
    source: &str,
    module_bound: &HashSet<String>,
    calls: &mut Vec<Call>,
) {
    let python = path.ends_with(".py");
    let receiver = if python { "self" } else { "this" };
    let mut cursor = root.walk();
    for item in root.named_children(&mut cursor) {
        let class = if item.kind() == "export_statement" {
            item.child_by_field_name("declaration")
        } else {
            Some(item)
        };
        let Some(class) =
            class.filter(|class| matches!(class.kind(), "class_definition" | "class_declaration"))
        else {
            continue;
        };
        let Some(name) = class
            .child_by_field_name("name")
            .and_then(|name| name.utf8_text(source.as_bytes()).ok())
        else {
            continue;
        };
        let Some(body) = class.child_by_field_name("body") else {
            continue;
        };
        if module_bound.contains(name) || class.child_by_field_name("superclasses").is_some() {
            continue;
        }
        let mut class_cursor = class.walk();
        if class
            .named_children(&mut class_cursor)
            .any(|child| matches!(child.kind(), "class_heritage" | "decorator"))
        {
            continue;
        }
        let mut body_cursor = body.walk();
        let members: Vec<_> = body.named_children(&mut body_cursor).collect();
        if members
            .iter()
            .any(|member| member.kind() == "decorated_definition")
        {
            continue;
        }
        let methods: Vec<_> = members
            .iter()
            .copied()
            .filter(|member| method_is_plain(*member, source, python))
            .collect();
        let mut class_bound = HashSet::new();
        for member in &members {
            if !is_function(*member) {
                bindings(*member, source, &mut class_bound);
            }
        }
        if methods.iter().any(|method| {
            method
                .child_by_field_name("name")
                .and_then(|name| name.utf8_text(source.as_bytes()).ok())
                .is_some_and(|name| {
                    class_bound.contains(name)
                        || matches!(name, "__getattribute__" | "__getattr__" | "__new__")
                })
        }) {
            continue;
        }
        if methods
            .iter()
            .filter_map(|method| method.child_by_field_name("body"))
            .any(|body| !receiver_is_safe(body, source, receiver))
        {
            continue;
        }
        for method in &methods {
            let Some(body) = method.child_by_field_name("body") else {
                continue;
            };
            fn visit(
                node: Node<'_>,
                source: &str,
                receiver: &str,
                class: &str,
                members: &[Node<'_>],
                calls: &mut Vec<Call>,
                line: usize,
            ) {
                if matches!(node.kind(), "call" | "call_expression") {
                    if let Some(function) =
                        node.child_by_field_name("function").filter(|function| {
                            matches!(function.kind(), "attribute" | "member_expression")
                        })
                    {
                        if let (Some(object), Some(target)) = (
                            function.child_by_field_name("object"),
                            function
                                .child_by_field_name("attribute")
                                .or_else(|| function.child_by_field_name("property")),
                        ) {
                            if object.utf8_text(source.as_bytes()).ok() == Some(receiver)
                                && matches!(target.kind(), "identifier" | "property_identifier")
                            {
                                if let Ok(target) = target.utf8_text(source.as_bytes()) {
                                    let candidates: Vec<_> = members
                                        .iter()
                                        .filter(|member| {
                                            member.child_by_field_name("name").and_then(|name| {
                                                name.utf8_text(source.as_bytes()).ok()
                                            }) == Some(target)
                                        })
                                        .collect();
                                    if let [candidate] = candidates.as_slice() {
                                        if method_is_plain(**candidate, source, receiver == "self")
                                        {
                                            calls.push(Call {
                                                source_line: line,
                                                callee: format!("{class}.{target}"),
                                            });
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                let mut cursor = node.walk();
                for child in node.named_children(&mut cursor) {
                    visit(child, source, receiver, class, members, calls, line);
                }
            }
            visit(
                body,
                source,
                receiver,
                name,
                &members,
                calls,
                method.start_position().row + 1,
            );
        }
    }
}

pub(crate) fn extract_inherits(path: &str, source: &str) -> io::Result<Vec<Call>> {
    let tree = parse_tree(path, source)?;
    let root = tree.root_node();
    let Some(bound) = module_bindings(root, path, source) else {
        return Ok(Vec::new());
    };
    let mut result = Vec::new();
    let mut cursor = root.walk();
    for item in root.named_children(&mut cursor) {
        let class = if item.kind() == "export_statement" {
            item.child_by_field_name("declaration")
        } else if item.kind() == "decorated_definition" {
            item.child_by_field_name("definition")
        } else {
            Some(item)
        };
        let Some(class) =
            class.filter(|node| matches!(node.kind(), "class_definition" | "class_declaration"))
        else {
            continue;
        };
        let bases = class.child_by_field_name("superclasses").or_else(|| {
            let mut children = class.walk();
            let heritage = class
                .named_children(&mut children)
                .find(|child| child.kind() == "class_heritage");
            heritage
        });
        let Some(bases) = bases else {
            continue;
        };
        let mut children = bases.walk();
        for candidate in bases.named_children(&mut children) {
            let base = if candidate.kind() == "extends_clause" {
                candidate.child_by_field_name("value")
            } else {
                Some(candidate)
            };
            if let Some(base) = base.filter(|node| node.kind() == "identifier") {
                if let Ok(name) = base.utf8_text(source.as_bytes()) {
                    if !bound.contains(name) {
                        result.push(Call {
                            source_line: class.start_position().row + 1,
                            callee: name.to_owned(),
                        });
                    }
                }
            }
        }
    }
    Ok(result)
}

pub(crate) fn extract_decorators(path: &str, source: &str) -> io::Result<Vec<Call>> {
    if !path.ends_with(".py") {
        return Ok(Vec::new());
    }
    let tree = parse_tree(path, source)?;
    let root = tree.root_node();
    let Some(bound) = module_bindings(root, path, source) else {
        return Ok(Vec::new());
    };
    fn visit(node: Node<'_>, source: &str, bound: &HashSet<String>, result: &mut Vec<Call>) {
        if node.kind() == "decorated_definition" {
            if let Some(definition) = node.child_by_field_name("definition") {
                let mut cursor = node.walk();
                for decorator in node
                    .named_children(&mut cursor)
                    .filter(|n| n.kind() == "decorator")
                {
                    let Some(expression) = decorator.named_child(0) else {
                        continue;
                    };
                    let name = if expression.kind() == "call" {
                        expression.child_by_field_name("function")
                    } else {
                        Some(expression)
                    };
                    if let Some(name) = name.filter(|n| n.kind() == "identifier") {
                        if let Ok(name) = name.utf8_text(source.as_bytes()) {
                            if !bound.contains(name) {
                                result.push(Call {
                                    source_line: definition.start_position().row + 1,
                                    callee: name.to_owned(),
                                });
                            }
                        }
                    }
                }
            }
        }
        let mut cursor = node.walk();
        for child in node.named_children(&mut cursor) {
            visit(child, source, bound, result);
        }
    }
    let mut result = Vec::new();
    visit(root, source, &bound, &mut result);
    Ok(result)
}
