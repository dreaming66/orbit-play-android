cmake_minimum_required(VERSION 3.22.1)

project(orbit_play_android)

set(CMAKE_CXX_STANDARD 14)

list(APPEND CMAKE_PROGRAM_PATH "/opt/homebrew/bin" "/usr/local/bin")
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../.build-venv/bin/python")
    set(PYTHON_EXECUTABLE "${CMAKE_CURRENT_SOURCE_DIR}/../.build-venv/bin/python" CACHE FILEPATH "" FORCE)
endif()

set(CHIAKI_ENABLE_TESTS OFF CACHE BOOL "" FORCE)
set(CHIAKI_ENABLE_CLI OFF CACHE BOOL "" FORCE)
set(CHIAKI_ENABLE_GUI OFF CACHE BOOL "" FORCE)
set(CHIAKI_ENABLE_SETSU OFF CACHE BOOL "" FORCE)
set(CHIAKI_ENABLE_STEAM_SHORTCUT OFF CACHE BOOL "" FORCE)
set(CHIAKI_ENABLE_STEAMDECK_NATIVE OFF CACHE BOOL "" FORCE)
set(CHIAKI_ENABLE_FFMPEG_DECODER OFF CACHE BOOL "" FORCE)
set(CHIAKI_ENABLE_PI_DECODER OFF CACHE BOOL "" FORCE)
set(CHIAKI_ENABLE_ANDROID ON CACHE BOOL "" FORCE)
set(CHIAKI_LIB_ENABLE_OPUS ON CACHE BOOL "" FORCE)
set(CHIAKI_LIB_OPUS_EXTERNAL_PROJECT ON CACHE BOOL "" FORCE)
set(CHIAKI_LIB_OPENSSL_EXTERNAL_PROJECT ON CACHE BOOL "" FORCE)
set(CHIAKI_LIB_JSONC_EXTERNAL_PROJECT ON CACHE BOOL "" FORCE)
set(CHIAKI_LIB_MINIUPNPC_EXTERNAL_PROJECT ON CACHE BOOL "" FORCE)

add_subdirectory("${CMAKE_CURRENT_SOURCE_DIR}/../third-party/chiaki-ng" chiaki-ng-build)

add_library(chiaki-jni SHARED
        src/main/cpp/chiaki-jni.c
        src/main/cpp/log.h
        src/main/cpp/log.c
        src/main/cpp/video-decoder.h
        src/main/cpp/video-decoder.c
        src/main/cpp/audio-decoder.h
        src/main/cpp/audio-decoder.c
        src/main/cpp/audio-output.h
        src/main/cpp/audio-output.cpp
        src/main/cpp/circular-fifo.hpp)

target_link_libraries(chiaki-jni chiaki-lib)

set(ORBIT_LINK_LIB "${CMAKE_CURRENT_SOURCE_DIR}/src/main/cpp/prebuilt/${ANDROID_ABI}/liborbit_link_android.a")
if(EXISTS "${ORBIT_LINK_LIB}")
    target_link_libraries(chiaki-jni "${ORBIT_LINK_LIB}")
    target_compile_definitions(chiaki-jni PRIVATE ORBIT_LINK_AVAILABLE=1)
endif()

find_library(ANDROID_LIB_LOG log)
find_library(ANDROID_LIB_MEDIANDK mediandk)
find_library(ANDROID_LIB_ANDROID android)
target_link_libraries(chiaki-jni "${ANDROID_LIB_LOG}" "${ANDROID_LIB_MEDIANDK}" "${ANDROID_LIB_ANDROID}")

find_package(oboe REQUIRED CONFIG)
target_link_libraries(chiaki-jni oboe::oboe)
