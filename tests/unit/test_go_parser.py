"""Go files are parsed into types, functions, methods, and call references."""

from __future__ import annotations

from pathlib import Path

from csegraph._core.languages.registry import registry

SOURCE = """\
package fix

type Pool struct{ n int }

func (p *Pool) Grow() { p.helper(); helperFn(); pkg.Do(1); fn := func() { inner() }; fn() }
func (p Pool) helper() {}
func (g *Gen[T]) Map() {}

type Sink interface {
	Flush() error
	io.Closer
}

type (
	A struct{}
	B int
)

func helperFn() {}
func init()     {}
func init()     {}
"""

FORMS = """\
package fix

import (
	"bytes"
	"example.com/fix/sub"
	"fmt"
	yaml "gopkg.in/yaml.v3"
)

type Cache struct{ n int }

type Pool struct {
	cache *Cache
	buf   bytes.Buffer
}

func (p *Pool) Run(arg *Cache, other Pool) {
	p.helper()
	p.cache.Get()
	p.buf.Write(nil)
	sub.Do()
	fmt.Println("x")
	yaml.Marshal(nil)
	arg.Get()
	local := &Cache{}
	local.Get()
	var viaVar Cache
	viaVar.Get()
	other.helper()
	freeFn()
	unknown().Get()
}
"""


def _parse(tmp_path: Path, text: str, name: str = "a.go"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return registry.for_extension(".go").parse(path, tmp_path)


def _by_name(parsed) -> dict[str, list[object]]:
    grouped: dict[str, list[object]] = {}
    for symbol in parsed.symbols:
        grouped.setdefault(symbol.name, []).append(symbol)
    return grouped


def test_types_functions_methods_and_interface_methods(tmp_path: Path) -> None:
    symbols = _by_name(_parse(tmp_path, SOURCE))
    for name in ("Pool", "Sink", "A", "B"):
        assert symbols[name][0].kind == "class"
    assert symbols["helperFn"][0].kind == "function"
    assert symbols["Pool.Grow"][0].kind == "method"
    assert symbols["Pool.helper"][0].kind == "method"
    assert symbols["Gen.Map"][0].kind == "method", "a generic receiver names the bare type"
    assert symbols["Sink.Flush"][0].kind == "method", "an interface method is a declaration"


def test_function_literal_calls_belong_to_the_enclosing_function(tmp_path: Path) -> None:
    grow = _by_name(_parse(tmp_path, SOURCE))["Pool.Grow"][0]
    assert {"helper", "helperFn", "Do", "inner"} <= set(grow.calls)


def test_repeated_init_functions_stay_separate(tmp_path: Path) -> None:
    parsed = _parse(tmp_path, SOURCE)
    assert len(_by_name(parsed)["init"]) == 2
    assert len({symbol.node_id for symbol in parsed.symbols}) == len(parsed.symbols)


def test_call_forms_follow_imports_and_written_types(tmp_path: Path) -> None:
    (tmp_path / "go.mod").write_text("module example.com/fix\n\ngo 1.21\n", encoding="utf-8")
    run = _by_name(_parse(tmp_path, FORMS))["Pool.Run"][0]
    refs = [(ref.name, ref.metadata) for ref in run.references]
    by_name: dict[str, list[dict[str, str]]] = {}
    for name, metadata in refs:
        by_name.setdefault(name, []).append(metadata)
    assert by_name["helper"][0]["form"] == "self"
    assert by_name["helper"][1]["receiver_type"] == "Pool"
    gets = [m.get("receiver_type") for m in by_name["Get"]]
    assert gets == ["Cache", "Cache", "Cache", "Cache", "call:.|unknown"]
    assert by_name["Write"][0]["receiver_type"] == "bytes.Buffer"
    assert by_name["Do"][0]["package_dir"] == "sub"
    assert by_name["Println"][0]["package_dir"] == "<external>"
    assert by_name["Marshal"][0]["package_dir"] == "<external>", "an aliased external import"
    assert by_name["freeFn"][0]["form"] == "free"


def test_vendor_and_testdata_are_not_indexed() -> None:
    assert {"vendor", "testdata"} <= registry.for_extension(".go").extra_excluded_dirs
