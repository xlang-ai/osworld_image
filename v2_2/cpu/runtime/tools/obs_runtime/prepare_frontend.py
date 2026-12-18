"""Build integration for reusing the pinned Flatpak's unchanged browser plugin."""

from pathlib import Path
import sys


BROWSER_INTERFACE = """
# Reuse the matching pinned Flatpak browser plugin. Rebuild only the frontend.
if(NOT TARGET OBS::browser-panels)
  add_library(task3050-browser-panels INTERFACE)
  add_library(OBS::browser-panels ALIAS task3050-browser-panels)
  target_sources(task3050-browser-panels INTERFACE "${CMAKE_SOURCE_DIR}/plugins/obs-browser/panel/browser-panel.hpp")
  target_include_directories(task3050-browser-panels INTERFACE "${CMAKE_SOURCE_DIR}/plugins/obs-browser/panel")
  target_compile_definitions(task3050-browser-panels INTERFACE BROWSER_AVAILABLE)
  add_library(obs-browser MODULE IMPORTED GLOBAL)
  set_target_properties(obs-browser PROPERTIES IMPORTED_LOCATION "/app/lib/obs-plugins/obs-browser.so")
  set_property(GLOBAL APPEND PROPERTY OBS_MODULES_ENABLED obs-browser)
endif()
"""


def prepare(source: Path) -> None:
    cmake = source / "CMakeLists.txt"
    text = cmake.read_text()
    anchor = "add_subdirectory(plugins)"
    if text.count(anchor) != 1:
        raise ValueError("Unexpected OBS root CMake layout")
    if "task3050-browser-panels" in text:
        raise ValueError("OBS source must be freshly extracted before preparation")
    cmake.write_text(text.replace(anchor, anchor + BROWSER_INTERFACE))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
