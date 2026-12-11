import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.net.URI;
import java.nio.file.FileSystem;
import java.nio.file.FileSystems;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.TreeSet;
import java.util.stream.Stream;

/**
 * Names of the instance methods the Java SE API defines, read from the running JDK by
 * reflection. Prints one name per line.
 *
 * <p>Covers every public or protected non-static method declared by a class in a `java.*` module,
 * including `Object`'s. A call such as `value.get()` on an unknown receiver may reach any of them,
 * so it is not linked to a repository method that happens to share the name.
 */
public class JdkMembers {
  public static void main(String[] args) throws Exception {
    FileSystem jrt = FileSystems.getFileSystem(URI.create("jrt:/"));
    TreeSet<String> names = new TreeSet<>();
    // Optional arguments restrict the modules read; with none, every `java.*` module is read.
    java.util.Set<String> only = new java.util.HashSet<>(java.util.Arrays.asList(args));
    for (Module module : ModuleLayer.boot().modules()) {
      if (!module.getName().startsWith("java.")) continue;
      if (!only.isEmpty() && !only.contains(module.getName())) continue;
      Path root = jrt.getPath("/modules", module.getName());
      try (Stream<Path> walk = Files.walk(root)) {
        for (Path file : (Iterable<Path>) walk::iterator) {
          String text = root.relativize(file).toString();
          if (!text.endsWith(".class") || text.equals("module-info.class")) continue;
          String className = text.substring(0, text.length() - ".class".length()).replace('/', '.');
          String packageName = className.contains(".")
              ? className.substring(0, className.lastIndexOf('.')) : "";
          if (!module.isExported(packageName)) continue;
          try {
            Class<?> type = Class.forName(className, false, null);
            for (Method method : type.getDeclaredMethods()) {
              int mods = method.getModifiers();
              if ((Modifier.isPublic(mods) || Modifier.isProtected(mods))
                  && !Modifier.isStatic(mods) && !method.isSynthetic() && !method.isBridge()) {
                names.add(method.getName());
              }
            }
          } catch (Throwable ignored) {
            // a class that cannot be loaded without its platform is skipped
          }
        }
      }
    }
    names.forEach(System.out::println);
  }
}
