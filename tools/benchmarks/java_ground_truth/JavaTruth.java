import com.sun.source.tree.ClassTree;
import com.sun.source.tree.CompilationUnitTree;
import com.sun.source.tree.ExpressionTree;
import com.sun.source.tree.IdentifierTree;
import com.sun.source.tree.LineMap;
import com.sun.source.tree.MemberSelectTree;
import com.sun.source.tree.MethodInvocationTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.util.JavacTask;
import com.sun.source.util.SourcePositions;
import com.sun.source.util.TreePath;
import com.sun.source.util.TreePathScanner;
import com.sun.source.util.Trees;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.lang.model.element.Element;
import javax.lang.model.element.ElementKind;
import javax.tools.JavaCompiler;
import javax.tools.JavaFileObject;
import javax.tools.StandardJavaFileManager;
import javax.tools.ToolProvider;

/**
 * Ground truth for Java repositories, from javac itself (not tree-sitter).
 *
 * <p>Usage: java -Xmx6g JavaTruth.java REPO_ROOT &lt; files.json (a JSON array of repository
 * relative .java paths). Output, one JSON object:
 *
 * <ul>
 *   <li>defs: name -> [[path, line, kind, qualified, start_line]]. Kind "function" is every
 *       method declaration, abstract or not; "class" is a class, interface, enum, record, or
 *       annotation type. Constructors are not definitions. line is the line of the method name,
 *       start_line the first annotation or modifier line.
 *   <li>calls: name -> [path]. Every method invocation, keyed by the invoked name, except a call
 *       to the enclosing method's own name (as in the Python, JS and Rust truth).
 *   <li>resolved: [[def_path, def_line, name, caller_path, count]]. The same invocations, but
 *       only those javac resolves to a method declared in the repository, keyed by that method's
 *       declaration. This is the type-resolved truth: `list.add(x)` is JDK `List.add`, never a
 *       repository `add`.
 *   <li>unresolved: name -> [path]. Invocations javac could not resolve (a missing dependency
 *       leaves the receiver's type unknown), so the truth can neither confirm nor deny that
 *       they call a repository method of that name.
 *   <li>analysed: every file that was parsed and attributed. parsed, resolution_errors,
 *       invocations, invocations_resolved, invocations_in_repo: counts.
 * </ul>
 *
 * <p>Sources are attributed with the repository's own source roots on -sourcepath and no class
 * path, so calls into external libraries stay unresolved. They count in `calls` and not in
 * `resolved`.
 */
public class JavaTruth {
  private static final Pattern PACKAGE = Pattern.compile("^\\s*package\\s+([\\w.]+)\\s*;", Pattern.MULTILINE);

  record Def(String path, int line, String kind, String qualified, int startLine) {}

  public static void main(String[] args) throws Exception {
    Path root = Paths.get(args[0]).toAbsolutePath().normalize();
    List<String> files = readFiles();
    Set<String> sourceRoots = new LinkedHashSet<>();
    List<Path> paths = new ArrayList<>();
    for (String rel : files) {
      if (rel.endsWith("module-info.java")) continue;
      Path file = root.resolve(rel);
      if (!Files.isRegularFile(file)) continue;
      paths.add(file);
      String text = Files.readString(file, StandardCharsets.ISO_8859_1);
      Matcher m = PACKAGE.matcher(text);
      Path dir = file.getParent();
      if (m.find()) {
        int depth = m.group(1).split("\\.").length;
        for (int i = 0; i < depth && dir != null; i++) dir = dir.getParent();
      }
      if (dir != null) sourceRoots.add(dir.toString());
    }

    JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
    StandardJavaFileManager fm = compiler.getStandardFileManager(null, null, StandardCharsets.UTF_8);
    List<JavaFileObject> units = new ArrayList<>();
    for (JavaFileObject unit : fm.getJavaFileObjectsFromPaths(paths)) units.add(unit);
    List<String> options = List.of(
        "-proc:none", "-implicit:none", "-Xlint:none", "-XDshould-stop.ifError=FLOW",
        "-Xmaxerrs", "10000000", "--source-path", String.join(java.io.File.pathSeparator, sourceRoots),
        "-d", Files.createTempDirectory("javatruth").toString());
    int[] errors = {0};
    long[] invocations = {0, 0, 0}; // all, resolved to any element, resolved into the repository
    JavacTask task = (JavacTask) compiler.getTask(null, fm, d -> {
      if (d.getKind() == javax.tools.Diagnostic.Kind.ERROR) errors[0]++;
    }, options, null, units);
    Iterable<? extends CompilationUnitTree> trees = task.parse();
    task.analyze();
    Trees treeUtil = Trees.instance(task);

    Map<String, List<Def>> defs = new TreeMap<>();
    Map<String, Set<String>> calls = new TreeMap<>();
    Map<String, int[]> resolved = new TreeMap<>();
    Map<String, Set<String>> unresolved = new TreeMap<>();
    Set<String> analysed = new TreeSet<>();
    SourcePositions positions = treeUtil.getSourcePositions();

    for (CompilationUnitTree unit : trees) {
      String rel = relative(root, unit.getSourceFile().toUri().getPath());
      if (rel == null) continue;
      analysed.add(rel);
      String text = unit.getSourceFile().getCharContent(true).toString();
      new TreePathScanner<Void, Void>() {
        final Deque<String> classes = new ArrayDeque<>();
        final Deque<String> methods = new ArrayDeque<>();
        final Deque<Element> methodElements = new ArrayDeque<>();

        @Override
        public Void visitClass(ClassTree node, Void unused) {
          String name = node.getSimpleName().toString();
          if (!name.isEmpty()) {
            long start = positions.getStartPosition(unit, node);
            int line = (int) unit.getLineMap().getLineNumber(start);
            defs.computeIfAbsent(name, k -> new ArrayList<>()).add(new Def(rel, line, "class", name, line));
          }
          classes.push(name.isEmpty() ? "<anonymous>" : name);
          super.visitClass(node, unused);
          classes.pop();
          return null;
        }

        @Override
        public Void visitMethod(MethodTree node, Void unused) {
          String name = node.getName().toString();
          boolean constructor = name.equals("<init>");
          if (!constructor) {
            long start = positions.getStartPosition(unit, node);
            LineMap map = unit.getLineMap();
            int startLine = (int) map.getLineNumber(start);
            int line = nameLine(text, map, (int) start, name, startLine);
            String owner = classes.isEmpty() ? "" : classes.peek();
            defs.computeIfAbsent(name, k -> new ArrayList<>())
                .add(new Def(rel, line, "function", owner.isEmpty() ? name : owner + "." + name, startLine));
          }
          methods.push(constructor ? "" : name);
          methodElements.push(treeUtil.getElement(getCurrentPath()) == null
              ? NONE : treeUtil.getElement(getCurrentPath()));
          super.visitMethod(node, unused);
          methodElements.pop();
          methods.pop();
          return null;
        }

        @Override
        public Void visitMethodInvocation(MethodInvocationTree node, Void unused) {
          String name = invokedName(node.getMethodSelect());
          // `super(...)` and `this(...)` call a constructor, not a method.
          if (name != null && !name.equals("super") && !name.equals("this")) {
            if (methods.isEmpty() || !methods.peek().equals(name)) {
              calls.computeIfAbsent(name, k -> new TreeSet<>()).add(rel);
            }
            Element target = treeUtil.getElement(getCurrentPath());
            invocations[0]++;
            if (target == null || target.getKind() != ElementKind.METHOD) {
              unresolved.computeIfAbsent(name, k -> new TreeSet<>()).add(rel);
            }
            if (target != null && target.getKind() == ElementKind.METHOD) {
              invocations[1]++;
              boolean recursion = !methodElements.isEmpty() && methodElements.peek().equals(target);
              TreePath declaration = treeUtil.getPath(target);
              if (declaration != null && !recursion) {
                CompilationUnitTree declUnit = declaration.getCompilationUnit();
                String declRel = relative(root, declUnit.getSourceFile().toUri().getPath());
                if (declRel != null) {
                  invocations[2]++;
                  try {
                    String declText = declUnit.getSourceFile().getCharContent(true).toString();
                    long start = positions.getStartPosition(declUnit, declaration.getLeaf());
                    LineMap map = declUnit.getLineMap();
                    int startLine = (int) map.getLineNumber(start);
                    int line = nameLine(declText, map, (int) start, target.getSimpleName().toString(), startLine);
                    String key = declRel + "\u0000" + line + "\u0000" + target.getSimpleName() + "\u0000" + rel;
                    resolved.computeIfAbsent(key, k -> new int[1])[0]++;
                  } catch (IOException ignored) {
                    // a declaration we cannot read is not counted
                  }
                }
              }
            }
          }
          return super.visitMethodInvocation(node, unused);
        }
      }.scan(new TreePath(unit), null);
    }

    StringBuilder out = new StringBuilder("{\"defs\":{");
    boolean first = true;
    for (Map.Entry<String, List<Def>> e : defs.entrySet()) {
      if (!first) out.append(',');
      first = false;
      out.append(json(e.getKey())).append(":[");
      boolean innerFirst = true;
      for (Def d : e.getValue()) {
        if (!innerFirst) out.append(',');
        innerFirst = false;
        out.append('[').append(json(d.path)).append(',').append(d.line).append(',')
            .append(json(d.kind)).append(',').append(json(d.qualified)).append(',')
            .append(d.startLine).append(']');
      }
      out.append(']');
    }
    out.append("},\"calls\":{");
    first = true;
    for (Map.Entry<String, Set<String>> e : calls.entrySet()) {
      if (!first) out.append(',');
      first = false;
      out.append(json(e.getKey())).append(":[");
      boolean innerFirst = true;
      for (String path : e.getValue()) {
        if (!innerFirst) out.append(',');
        innerFirst = false;
        out.append(json(path));
      }
      out.append(']');
    }
    out.append("},\"resolved\":[");
    first = true;
    for (Map.Entry<String, int[]> e : resolved.entrySet()) {
      String[] parts = e.getKey().split("\u0000");
      if (!first) out.append(',');
      first = false;
      out.append('[').append(json(parts[0])).append(',').append(parts[1]).append(',')
          .append(json(parts[2])).append(',').append(json(parts[3])).append(',')
          .append(e.getValue()[0]).append(']');
    }
    out.append("],\"unresolved\":{");
    first = true;
    for (Map.Entry<String, Set<String>> e : unresolved.entrySet()) {
      if (!first) out.append(',');
      first = false;
      out.append(json(e.getKey())).append(":[");
      boolean innerFirst = true;
      for (String path : e.getValue()) {
        if (!innerFirst) out.append(',');
        innerFirst = false;
        out.append(json(path));
      }
      out.append(']');
    }
    out.append("},\"analysed\":[");
    first = true;
    for (String path : analysed) {
      if (!first) out.append(',');
      first = false;
      out.append(json(path));
    }
    out.append("],\"parsed\":").append(analysed.size())
        .append(",\"resolution_errors\":").append(errors[0])
        .append(",\"invocations\":").append(invocations[0])
        .append(",\"invocations_resolved\":").append(invocations[1])
        .append(",\"invocations_in_repo\":").append(invocations[2]).append('}');
    System.out.print(out);
  }

  private static final Element NONE = new Element() {
    public javax.lang.model.type.TypeMirror asType() { return null; }
    public ElementKind getKind() { return ElementKind.OTHER; }
    public java.util.Set<javax.lang.model.element.Modifier> getModifiers() { return Set.of(); }
    public javax.lang.model.element.Name getSimpleName() { return null; }
    public Element getEnclosingElement() { return null; }
    public List<? extends Element> getEnclosedElements() { return List.of(); }
    public List<? extends javax.lang.model.element.AnnotationMirror> getAnnotationMirrors() { return List.of(); }
    public <A extends java.lang.annotation.Annotation> A getAnnotation(Class<A> c) { return null; }
    public <A extends java.lang.annotation.Annotation> A[] getAnnotationsByType(Class<A> c) { return null; }
    public <R, P> R accept(javax.lang.model.element.ElementVisitor<R, P> v, P p) { return null; }
  };

  private static String invokedName(ExpressionTree select) {
    if (select instanceof IdentifierTree id) return id.getName().toString();
    if (select instanceof MemberSelectTree member) return member.getIdentifier().toString();
    return null;
  }

  /** The line of the method name: the first `name(` at or after the method's first token. */
  private static int nameLine(String text, LineMap map, int start, String name, int fallback) {
    Matcher m = Pattern.compile("\\b" + Pattern.quote(name) + "\\s*\\(").matcher(text);
    if (start >= 0 && m.find(start)) return (int) map.getLineNumber(m.start());
    return fallback;
  }

  private static String relative(Path root, String absolute) {
    Path path = Paths.get(absolute).toAbsolutePath().normalize();
    return path.startsWith(root) ? root.relativize(path).toString().replace('\\', '/') : null;
  }

  private static List<String> readFiles() throws IOException {
    StringBuilder text = new StringBuilder();
    try (BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
      in.lines().forEach(text::append);
    }
    List<String> files = new ArrayList<>();
    Matcher m = Pattern.compile("\"((?:[^\"\\\\]|\\\\.)*)\"").matcher(text);
    while (m.find()) files.add(m.group(1).replace("\\\"", "\"").replace("\\\\", "\\"));
    return files;
  }

  private static String json(String value) {
    StringBuilder sb = new StringBuilder("\"");
    for (char c : value.toCharArray()) {
      switch (c) {
        case '"' -> sb.append("\\\"");
        case '\\' -> sb.append("\\\\");
        case '\n' -> sb.append("\\n");
        case '\r' -> sb.append("\\r");
        case '\t' -> sb.append("\\t");
        default -> {
          if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
          else sb.append(c);
        }
      }
    }
    return sb.append('"').toString();
  }
}
