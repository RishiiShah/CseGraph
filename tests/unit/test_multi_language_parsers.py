from __future__ import annotations

from pathlib import Path

from csegraph._core.languages import registry


def _parse(tmp_path: Path, rel_path: str, source: str):
    file_path = tmp_path / rel_path
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(source, encoding="utf-8")
    parser = registry.for_extension(file_path.suffix)
    return parser.parse(file_path, tmp_path)


def test_c_parser_extracts_structs_functions_calls_and_includes(tmp_path: Path):
    parsed = _parse(
        tmp_path,
        "src/math.c",
        """#include <stdio.h>
#include "math.h"

#ifdef USE_FAST
struct Point {
    int x;
    int y;
};

int *alloc_point(int x) {
    printf("alloc");
    return 0;
}
#endif
""",
    )
    assert parsed.language == "c"
    assert parsed.imports == ["math.h", "stdio.h"]
    names = {s.name: s for s in parsed.symbols}
    assert "Point" in names
    assert names["Point"].kind == "class"
    assert "alloc_point" in names
    assert names["alloc_point"].kind == "function"
    assert "printf" in names["alloc_point"].calls


def test_cpp_parser_extracts_namespaces_classes_heritage_and_calls(tmp_path: Path):
    parsed = _parse(
        tmp_path,
        "src/service.cpp",
        """#include "base.hpp"

namespace app {
class Base {};

class Service : public Base {
public:
    Service() {}
    /// Run the service loop.
    void run() {
        helper();
        this->stop();
    }
    void stop();
};

void Service::stop() {}

void dispatch() {
    Service s;
    s.run();
    app::helper();
}
}
""",
    )
    assert parsed.language == "cpp"
    assert parsed.imports == ["base.hpp"]
    by_name = {s.name: s for s in parsed.symbols}
    assert "Base" in by_name
    assert "Service" in by_name
    assert "Base" in by_name["Service"].bases
    assert "Service.run" in by_name
    assert by_name["Service.run"].kind == "method"
    assert by_name["Service.run"].docstring == "Run the service loop."
    assert "Service.stop" in by_name
    assert by_name["Service.stop"].kind == "method"
    assert by_name["Service.stop"].parent_symbol_id == by_name["Service"].node_id
    assert set(by_name["Service.run"].calls) >= {"helper", "stop"}
    assert "dispatch" in by_name
    assert set(by_name["dispatch"].calls) >= {"run", "helper"}


def test_csharp_parser_extracts_types_constructors_heritage_and_calls(tmp_path: Path):
    parsed = _parse(
        tmp_path,
        "src/Service.cs",
        """using System;
using MyApp.Core;

namespace MyApp {
    public interface IRunner {
        void Run();
    }

    public class Service : BaseService, IRunner {
        public Service() {}
        public void Run() {
            Helper();
            this.Stop();
            Console.WriteLine("ok");
            new Worker();
        }
    }
}
""",
    )
    assert parsed.language == "csharp"
    assert parsed.imports == ["MyApp.Core", "System"]
    by_name = {s.name: s for s in parsed.symbols}
    assert "IRunner" in by_name
    assert "Service" in by_name
    assert set(by_name["Service"].bases) >= {"BaseService", "IRunner"}
    assert "Service.<init>" in by_name
    assert "Service.Run" in by_name
    assert set(by_name["Service.Run"].calls) >= {"Helper", "Stop", "WriteLine", "Worker"}


def test_ruby_parser_extracts_modules_classes_methods_and_requires(tmp_path: Path):
    parsed = _parse(
        tmp_path,
        "lib/service.rb",
        """require "json"
require_relative "./helper"

module App
  class Base
  end

  class Service < Base
    # Run the service.
    def run
      helper()
      self.stop
      Helper.create
    end
  end
end
""",
    )
    assert parsed.language == "ruby"
    assert parsed.imports == ["./helper", "json"]
    by_name = {s.name: s for s in parsed.symbols}
    assert "App" in by_name
    assert "Service" in by_name
    assert "Base" in by_name["Service"].bases
    assert "Service.run" in by_name
    assert by_name["Service.run"].docstring == "Run the service."
    assert set(by_name["Service.run"].calls) >= {"helper", "stop", "create"}


def test_php_parser_extracts_classes_traits_heritage_calls_and_imports(tmp_path: Path):
    parsed = _parse(
        tmp_path,
        "src/Service.php",
        """<?php
namespace App\\Core;

use App\\BaseService;
require_once "helper.php";

interface IRunner {
    public function run();
}

class Service extends BaseService implements IRunner {
    public function run() {
        helper();
        $this->stop();
        Helper::create();
        new Worker();
    }
}

trait Loggable {
    public function log() {}
}
""",
    )
    assert parsed.language == "php"
    assert parsed.imports == ["App\\BaseService", "helper.php"]
    by_name = {s.name: s for s in parsed.symbols}
    assert "IRunner" in by_name
    assert "Service" in by_name
    assert "Loggable" in by_name
    assert set(by_name["Service"].bases) >= {"BaseService", "IRunner"}
    assert "Service.run" in by_name
    assert set(by_name["Service.run"].calls) >= {"helper", "stop", "create", "Worker"}


def test_kotlin_parser_extracts_classes_objects_heritage_and_calls(tmp_path: Path):
    parsed = _parse(
        tmp_path,
        "src/Service.kt",
        """package app.core

import app.BaseService

interface Runner {
    fun run()
}

class Service : BaseService(), Runner {
    override fun run() {
        helper()
        this.stop()
        Helper.create()
    }
}

object Registry {
    fun get() {}
}

fun Service.extFn() {
    helper()
}

fun topFn() {
    Registry.get()
}
""",
    )
    assert parsed.language == "kotlin"
    assert parsed.imports == ["app.BaseService"]
    by_name = {s.name: s for s in parsed.symbols}
    assert "Runner" in by_name
    assert "Service" in by_name
    assert "Registry" in by_name
    assert set(by_name["Service"].bases) >= {"BaseService", "Runner"}
    assert "Service.run" in by_name
    assert set(by_name["Service.run"].calls) >= {"helper", "stop", "create"}
    assert "Service.extFn" in by_name
    assert by_name["Service.extFn"].kind == "method"
    assert by_name["Service.extFn"].parent_symbol_id == by_name["Service"].node_id
    assert "topFn" in by_name
    assert "get" in by_name["topFn"].calls


def test_swift_parser_extracts_protocols_classes_inits_and_calls(tmp_path: Path):
    parsed = _parse(
        tmp_path,
        "Sources/Service.swift",
        """import Foundation

protocol Runner {
    func run()
}

class Service: BaseService, Runner {
    init() {}
    func run() {
        helper()
        self.stop()
        Helper.create()
    }
}

extension Service {
    func extFn() {
        helper()
    }
}

func topFn() {
    helper()
}
""",
    )
    assert parsed.language == "swift"
    assert parsed.imports == ["Foundation"]
    by_name = {s.name: s for s in parsed.symbols}
    assert "Runner" in by_name
    assert "Service" in by_name
    assert set(by_name["Service"].bases) >= {"BaseService", "Runner"}
    assert "Service.<init>" in by_name
    assert "Service.run" in by_name
    assert set(by_name["Service.run"].calls) >= {"helper", "stop", "create"}
    assert "Service.extFn" in by_name
    assert by_name["Service.extFn"].kind == "method"
    assert by_name["Service.extFn"].parent_symbol_id == by_name["Service"].node_id
    assert "topFn" in by_name
    assert "helper" in by_name["topFn"].calls


def test_new_language_edge_cases_do_not_crash_parser(tmp_path: Path):
    cpp_parsed = _parse(
        tmp_path,
        "edge.cpp",
        "template <typename T>\nclass Box {};\nvoid ok_fn() {}\n",
    )
    assert "ok_fn" in {s.name for s in cpp_parsed.symbols}

    rb_parsed = _parse(
        tmp_path,
        "edge.rb",
        "def with_heredoc\n  s = <<~TXT\n    hello\n  TXT\n  helper(s)\nend\n",
    )
    assert "with_heredoc" in {s.name for s in rb_parsed.symbols}

    php_parsed = _parse(
        tmp_path,
        "edge.php",
        "<div>hi</div>\n<?php\nfunction rendered() { return 1; }\n?>\n",
    )
    assert "rendered" in {s.name for s in php_parsed.symbols}
