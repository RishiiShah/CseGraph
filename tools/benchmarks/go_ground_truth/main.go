// Ground truth for Go repositories, from go/parser and go/types (not tree-sitter).
//
// Usage: go_ground_truth REPO_ROOT < files.json   (files.json: JSON array of repo-relative
// .go paths, used to restrict the output to tracked files). Output, one JSON object:
//
//	defs:       name -> [[path, line, kind, qualified, start_line]]
//	            kind "function" is a function, a method, or an interface method; "class" is a
//	            named type. line is the line of the name, start_line the line of `func`.
//	calls:      name -> [path]. Every call expression keyed by the called name, except a call
//	            to the enclosing function's own name (as in the other truths).
//	resolved:   [[def_path, def_line, name, caller_path, count]]. The same calls, only those
//	            go/types resolves to a function declared in the repository, keyed by that
//	            declaration. `buf.Write(x)` on a bytes.Buffer is never a repository `Write`.
//	unresolved: name -> [path]. Calls go/types could not resolve (a package failed to load).
//	analysed:   every repository file that was type-checked. Files excluded by build
//	            constraints for this machine are not analysed.
//	parsed, packages_with_errors, invocations, invocations_resolved, invocations_in_repo.
//
// Test files are loaded with their packages, so a call in a _test.go file counts.
package main

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/token"
	"go/types"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"golang.org/x/tools/go/packages"
)

type def struct {
	Path      string
	Line      int
	Kind      string
	Qualified string
	Start     int
}

// stdMembers prints every exported method name that a type in the Go standard library has, one
// per line: concrete methods on T and *T (including promoted ones) and interface methods.
func stdMembers() {
	cfg := &packages.Config{
		Mode: packages.NeedName | packages.NeedImports | packages.NeedDeps | packages.NeedTypes,
		Env:  append(os.Environ(), "GOTOOLCHAIN=local"),
	}
	pkgs, err := packages.Load(cfg, "std")
	if err != nil {
		fmt.Fprintln(os.Stderr, "load:", err)
		os.Exit(1)
	}
	names := map[string]bool{}
	for _, pkg := range pkgs {
		if strings.Contains(pkg.PkgPath, "internal") || strings.Contains(pkg.PkgPath, "vendor") || pkg.Types == nil {
			continue
		}
		scope := pkg.Types.Scope()
		for _, name := range scope.Names() {
			obj, ok := scope.Lookup(name).(*types.TypeName)
			if !ok || !obj.Exported() {
				continue
			}
			for _, t := range []types.Type{obj.Type(), types.NewPointer(obj.Type())} {
				set := types.NewMethodSet(t)
				for i := 0; i < set.Len(); i++ {
					if fn := set.At(i).Obj(); fn.Exported() {
						names[fn.Name()] = true
					}
				}
			}
		}
	}
	list := make([]string, 0, len(names))
	for n := range names {
		list = append(list, n)
	}
	sort.Strings(list)
	fmt.Println(strings.Join(list, "\n"))
}

func main() {
	if os.Args[1] == "--std-members" {
		stdMembers()
		return
	}
	root, _ := filepath.Abs(os.Args[1])
	root, _ = filepath.EvalSymlinks(root)
	input, _ := io.ReadAll(os.Stdin)
	var listed []string
	_ = json.Unmarshal(input, &listed)
	tracked := map[string]bool{}
	for _, rel := range listed {
		tracked[rel] = true
	}

	cfg := &packages.Config{
		Mode: packages.NeedName | packages.NeedFiles | packages.NeedCompiledGoFiles |
			packages.NeedImports | packages.NeedDeps | packages.NeedTypes | packages.NeedSyntax |
			packages.NeedTypesInfo,
		Dir:   root,
		Tests: true,
		Env:   append(os.Environ(), "GOFLAGS=-mod=mod", "GOTOOLCHAIN=local"),
	}
	pkgs, err := packages.Load(cfg, "./...")
	if err != nil {
		fmt.Fprintln(os.Stderr, "load:", err)
		os.Exit(1)
	}

	rel := func(path string) string {
		resolved, err := filepath.EvalSymlinks(path)
		if err != nil {
			resolved = path
		}
		r, err := filepath.Rel(root, resolved)
		if err != nil || strings.HasPrefix(r, "..") {
			return ""
		}
		return filepath.ToSlash(r)
	}

	defs := map[string][]def{}
	seenDef := map[string]bool{}
	calls := map[string]map[string]bool{}
	unresolved := map[string]map[string]bool{}
	resolved := map[string]int{}
	seenCall := map[string]bool{}
	analysed := map[string]bool{}
	var invocations, invocationsResolved, invocationsInRepo int
	withErrors := 0

	add := func(m map[string]map[string]bool, name, path string) {
		if m[name] == nil {
			m[name] = map[string]bool{}
		}
		m[name][path] = true
	}

	for _, pkg := range pkgs {
		if len(pkg.Errors) > 0 {
			withErrors++
		}
		fset := pkg.Fset
		for _, file := range pkg.Syntax {
			path := rel(fset.File(file.Pos()).Name())
			if path == "" || !tracked[path] {
				continue
			}
			analysed[path] = true
			lineOf := func(p token.Pos) int { return fset.Position(p).Line }

			// Definitions, once per file however many package variants contain it.
			if !seenDef[path] {
				seenDef[path] = true
				for _, decl := range file.Decls {
					switch d := decl.(type) {
					case *ast.FuncDecl:
						name := d.Name.Name
						qualified := name
						if d.Recv != nil && len(d.Recv.List) > 0 {
							qualified = receiverName(d.Recv.List[0].Type) + "." + name
						}
						defs[name] = append(defs[name], def{path, lineOf(d.Name.Pos()), "function", qualified, lineOf(d.Pos())})
					case *ast.GenDecl:
						for _, spec := range d.Specs {
							ts, ok := spec.(*ast.TypeSpec)
							if !ok {
								continue
							}
							defs[ts.Name.Name] = append(defs[ts.Name.Name], def{path, lineOf(ts.Name.Pos()), "class", ts.Name.Name, lineOf(ts.Pos())})
							if it, ok := ts.Type.(*ast.InterfaceType); ok {
								for _, m := range it.Methods.List {
									for _, n := range m.Names {
										if _, isFunc := m.Type.(*ast.FuncType); isFunc {
											defs[n.Name] = append(defs[n.Name], def{path, lineOf(n.Pos()), "function", ts.Name.Name + "." + n.Name, lineOf(n.Pos())})
										}
									}
								}
							}
						}
					}
				}
			}

			enclosing := []string{}
			enclosingObj := []types.Object{}
			var visit func(n ast.Node) bool
			visit = func(n ast.Node) bool {
				switch node := n.(type) {
				case *ast.FuncDecl:
					enclosing = append(enclosing, node.Name.Name)
					enclosingObj = append(enclosingObj, pkg.TypesInfo.Defs[node.Name])
					if node.Body != nil {
						ast.Inspect(node.Body, visit)
					}
					enclosing = enclosing[:len(enclosing)-1]
					enclosingObj = enclosingObj[:len(enclosingObj)-1]
					return false
				case *ast.CallExpr:
					var ident *ast.Ident
					switch fun := node.Fun.(type) {
					case *ast.Ident:
						ident = fun
					case *ast.SelectorExpr:
						ident = fun.Sel
					case *ast.IndexExpr: // generic instantiation f[T](x)
						if id, ok := fun.X.(*ast.Ident); ok {
							ident = id
						}
					}
					if ident == nil {
						return true
					}
					position := fset.Position(ident.Pos())
					key := fmt.Sprintf("%s:%d:%d", path, position.Line, position.Column)
					if seenCall[key] {
						return true
					}
					seenCall[key] = true
					name := ident.Name
					if len(enclosing) == 0 || enclosing[len(enclosing)-1] != name {
						add(calls, name, path)
					}
					// A conversion such as []byte(x) or MyType(x) is not a call.
					if tv, ok := pkg.TypesInfo.Types[node.Fun]; ok && tv.IsType() {
						return true
					}
					invocations++
					obj := pkg.TypesInfo.Uses[ident]
					fn, isFunc := obj.(*types.Func)
					if !isFunc {
						if obj == nil {
							add(unresolved, name, path)
						}
						return true
					}
					invocationsResolved++
					fn = fn.Origin()
					if len(enclosingObj) > 0 && enclosingObj[len(enclosingObj)-1] == types.Object(fn) {
						return true // recursion
					}
					if fn.Pkg() == nil {
						return true
					}
					defPos := fn.Pos()
					if !defPos.IsValid() {
						return true
					}
					defPath := rel(fset.Position(defPos).Filename)
					if defPath == "" {
						return true
					}
					invocationsInRepo++
					resolved[fmt.Sprintf("%s\x00%d\x00%s\x00%s", defPath, fset.Position(defPos).Line, fn.Name(), path)]++
				}
				return true
			}
			for _, decl := range file.Decls {
				switch d := decl.(type) {
				case *ast.FuncDecl:
					visit(d)
				default:
					ast.Inspect(d, visit)
				}
			}
		}
	}

	out := map[string]any{}
	defsOut := map[string][][]any{}
	for name, items := range defs {
		for _, d := range items {
			defsOut[name] = append(defsOut[name], []any{d.Path, d.Line, d.Kind, d.Qualified, d.Start})
		}
	}
	out["defs"] = defsOut
	out["calls"] = sets(calls)
	out["unresolved"] = sets(unresolved)
	rows := [][]any{}
	keys := make([]string, 0, len(resolved))
	for k := range resolved {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		parts := strings.Split(k, "\x00")
		var line int
		fmt.Sscanf(parts[1], "%d", &line)
		rows = append(rows, []any{parts[0], line, parts[2], parts[3], resolved[k]})
	}
	out["resolved"] = rows
	files := make([]string, 0, len(analysed))
	for f := range analysed {
		files = append(files, f)
	}
	sort.Strings(files)
	out["analysed"] = files
	out["parsed"] = len(files)
	out["packages_with_errors"] = withErrors
	out["invocations"] = invocations
	out["invocations_resolved"] = invocationsResolved
	out["invocations_in_repo"] = invocationsInRepo
	_ = json.NewEncoder(os.Stdout).Encode(out)
}

func sets(m map[string]map[string]bool) map[string][]string {
	out := map[string][]string{}
	for name, paths := range m {
		list := make([]string, 0, len(paths))
		for p := range paths {
			list = append(list, p)
		}
		sort.Strings(list)
		out[name] = list
	}
	return out
}

func receiverName(expr ast.Expr) string {
	switch t := expr.(type) {
	case *ast.StarExpr:
		return receiverName(t.X)
	case *ast.Ident:
		return t.Name
	case *ast.IndexExpr:
		return receiverName(t.X)
	case *ast.IndexListExpr:
		return receiverName(t.X)
	}
	return "<anonymous>"
}
