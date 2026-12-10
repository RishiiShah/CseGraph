//! Ground truth for Rust repositories, from the `syn` parser (not tree-sitter).
//!
//! Usage: rust_ground_truth REPO_ROOT < files.json
//!   files.json is a JSON array of repository-relative `.rs` paths.
//! Output: {"defs": {name: [[path, line, kind, qualified, start_line]]},
//!          "calls": {name: [path]}, "members": [name], "parsed": N, "failed": N}
//! `members` holds the names a caller could use as `value.name()`: public methods with a
//! `self` receiver, receiver methods of trait impls, and receiver trait method declarations.
//!
//! Definitions: free functions, nested functions, impl methods, and trait methods that have
//! a default body (kind "function"); structs, enums, unions, traits, and type aliases
//! (kind "class", so a function sharing a type's name is not treated as unique).
//! `line` is the line of the `fn` keyword; `start_line` is the first attribute or
//! visibility line. Calls: every call expression and method call, keyed by the callee's last
//! path segment (`a::b()` and `x.b()` both count as `b`). Arguments of macros whose body
//! parses as comma separated expressions (`println!`, `assert_eq!`, `vec!`) or as statements
//! count as calls. Calls inside macros of any other shape are not in the truth.
//! A call to the enclosing function's own name is ignored, as in the Python and JS truth.

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::path::Path;

use syn::punctuated::Punctuated;
use syn::spanned::Spanned;
use syn::visit::{self, Visit};
use syn::{Expr, ExprCall, ExprMethodCall, ImplItemFn, ItemFn, Macro, TraitItemFn, Token};

struct Collector<'a> {
    rel: &'a str,
    defs: &'a mut BTreeMap<String, Vec<(String, usize, &'static str, String, usize)>>,
    calls: &'a mut BTreeMap<String, BTreeSet<String>>,
    members: &'a mut BTreeSet<String>,
    trait_impl: Vec<bool>,
    functions: Vec<String>,
    owners: Vec<String>,
}

impl Collector<'_> {
    fn add_def(&mut self, name: &str, line: usize, kind: &'static str, qualified: String, start: usize) {
        self.defs
            .entry(name.to_string())
            .or_default()
            .push((self.rel.to_string(), line, kind, qualified, start));
    }

    fn add_call(&mut self, name: &str) {
        if self.functions.last().map(String::as_str) == Some(name) {
            return;
        }
        self.calls.entry(name.to_string()).or_default().insert(self.rel.to_string());
    }

    fn vis_line(vis: &syn::Visibility, fallback: usize) -> usize {
        match vis {
            syn::Visibility::Inherited => fallback,
            _ => vis.span().start().line.min(fallback),
        }
    }

    fn start_line(attrs: &[syn::Attribute], fallback: usize) -> usize {
        attrs.iter().map(|a| a.span().start().line).min().unwrap_or(fallback).min(fallback)
    }

    fn owner_name(ty: &syn::Type) -> String {
        match ty {
            syn::Type::Path(p) => p
                .path
                .segments
                .last()
                .map(|s| s.ident.to_string())
                .unwrap_or_else(|| "<anonymous>".into()),
            _ => "<anonymous>".into(),
        }
    }
}

impl<'ast> Visit<'ast> for Collector<'_> {
    fn visit_item_fn(&mut self, node: &'ast ItemFn) {
        let name = node.sig.ident.to_string();
        let line = node.sig.fn_token.span.start().line;
        let first = Self::vis_line(&node.vis, line);
        let start = Self::start_line(&node.attrs, first);
        self.add_def(&name, line, "function", name.clone(), start);
        self.functions.push(name);
        visit::visit_item_fn(self, node);
        self.functions.pop();
    }

    fn visit_impl_item_fn(&mut self, node: &'ast ImplItemFn) {
        let name = node.sig.ident.to_string();
        let line = node.sig.fn_token.span.start().line;
        let first = Self::vis_line(&node.vis, line);
        let start = Self::start_line(&node.attrs, first);
        let qualified = match self.owners.last() {
            Some(owner) => format!("{owner}::{name}"),
            None => name.clone(),
        };
        self.add_def(&name, line, "function", qualified, start);
        if node.sig.receiver().is_some()
            && (!matches!(node.vis, syn::Visibility::Inherited)
                || self.trait_impl.last().copied().unwrap_or(false))
        {
            self.members.insert(name.clone());
        }
        self.functions.push(name);
        visit::visit_impl_item_fn(self, node);
        self.functions.pop();
    }

    fn visit_trait_item_fn(&mut self, node: &'ast TraitItemFn) {
        if node.sig.receiver().is_some() {
            self.members.insert(node.sig.ident.to_string());
        }
        if node.default.is_none() {
            return;
        }
        let name = node.sig.ident.to_string();
        let line = node.sig.fn_token.span.start().line;
        let start = Self::start_line(&node.attrs, line);
        let qualified = match self.owners.last() {
            Some(owner) => format!("{owner}::{name}"),
            None => name.clone(),
        };
        self.add_def(&name, line, "function", qualified, start);
        self.functions.push(name);
        visit::visit_trait_item_fn(self, node);
        self.functions.pop();
    }

    fn visit_item_impl(&mut self, node: &'ast syn::ItemImpl) {
        self.owners.push(Self::owner_name(&node.self_ty));
        self.trait_impl.push(node.trait_.is_some());
        visit::visit_item_impl(self, node);
        self.trait_impl.pop();
        self.owners.pop();
    }

    fn visit_item_trait(&mut self, node: &'ast syn::ItemTrait) {
        let name = node.ident.to_string();
        let line = node.trait_token.span.start().line;
        self.add_def(&name, line, "class", name.clone(), line);
        self.owners.push(name);
        visit::visit_item_trait(self, node);
        self.owners.pop();
    }

    fn visit_item_struct(&mut self, node: &'ast syn::ItemStruct) {
        let name = node.ident.to_string();
        let line = node.struct_token.span.start().line;
        self.add_def(&name, line, "class", name.clone(), line);
        visit::visit_item_struct(self, node);
    }

    fn visit_item_enum(&mut self, node: &'ast syn::ItemEnum) {
        let name = node.ident.to_string();
        let line = node.enum_token.span.start().line;
        self.add_def(&name, line, "class", name.clone(), line);
        visit::visit_item_enum(self, node);
    }

    fn visit_item_union(&mut self, node: &'ast syn::ItemUnion) {
        let name = node.ident.to_string();
        let line = node.union_token.span.start().line;
        self.add_def(&name, line, "class", name.clone(), line);
        visit::visit_item_union(self, node);
    }

    fn visit_item_type(&mut self, node: &'ast syn::ItemType) {
        let name = node.ident.to_string();
        let line = node.type_token.span.start().line;
        self.add_def(&name, line, "class", name.clone(), line);
        visit::visit_item_type(self, node);
    }

    fn visit_expr_call(&mut self, node: &'ast ExprCall) {
        if let Expr::Path(path) = &*node.func {
            if let Some(segment) = path.path.segments.last() {
                let name = segment.ident.to_string();
                self.add_call(&name);
            }
        }
        visit::visit_expr_call(self, node);
    }

    fn visit_expr_method_call(&mut self, node: &'ast ExprMethodCall) {
        let name = node.method.to_string();
        self.add_call(&name);
        visit::visit_expr_method_call(self, node);
    }

    fn visit_macro(&mut self, node: &'ast Macro) {
        if let Ok(args) = node.parse_body_with(Punctuated::<Expr, Token![,]>::parse_terminated) {
            for expr in &args {
                self.visit_expr(expr);
            }
        } else if let Ok(stmts) = node.parse_body_with(syn::Block::parse_within) {
            for stmt in &stmts {
                self.visit_stmt(stmt);
            }
        }
        visit::visit_macro(self, node);
    }
}

fn main() {
    let root = std::env::args().nth(1).expect("usage: rust_ground_truth REPO_ROOT < files.json");
    let mut input = String::new();
    std::io::stdin().read_to_string(&mut input).expect("read stdin");
    let files: Vec<String> = serde_json::from_str(&input).expect("files.json must be a JSON array");
    let mut defs = BTreeMap::new();
    let mut calls = BTreeMap::new();
    let mut members = BTreeSet::new();
    let (mut parsed, mut failed) = (0usize, 0usize);
    for rel in &files {
        let Ok(text) = std::fs::read_to_string(Path::new(&root).join(rel)) else {
            failed += 1;
            continue;
        };
        let Ok(tree) = syn::parse_file(&text) else {
            failed += 1;
            continue;
        };
        parsed += 1;
        let mut collector = Collector {
            rel,
            defs: &mut defs,
            calls: &mut calls,
            members: &mut members,
            trait_impl: Vec::new(),
            functions: Vec::new(),
            owners: Vec::new(),
        };
        collector.visit_file(&tree);
    }
    let defs_json: BTreeMap<_, _> = defs
        .into_iter()
        .map(|(name, items)| {
            let rows: Vec<_> = items
                .into_iter()
                .map(|(rel, line, kind, qualified, start)| serde_json::json!([rel, line, kind, qualified, start]))
                .collect();
            (name, rows)
        })
        .collect();
    let calls_json: BTreeMap<_, _> =
        calls.into_iter().map(|(name, set)| (name, set.into_iter().collect::<Vec<_>>())).collect();
    let out = serde_json::json!({
        "defs": defs_json, "calls": calls_json, "members": members,
        "parsed": parsed, "failed": failed,
    });
    print!("{out}");
}
