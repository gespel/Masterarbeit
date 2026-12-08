cmake_minimum_required(VERSION 3.3)

project(neon)

add_executable(neon src/neon.c)

target_include_directories(neon PRIVATE include)