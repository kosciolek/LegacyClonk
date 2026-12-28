# LegacyClonk
#
# Copyright (c) 2023, The LegacyClonk Team and contributors
#
# Distributed under the terms of the ISC license; see accompanying file
# "COPYING" for details.
#
# "Clonk" is a registered trademark of Matthes Bender, used with permission.
# See accompanying file "TRADEMARK" for details.
#
# To redistribute this file separately, substitute the full license texts
# for the above references.

function (add_test_target TEST_NAME)
	if (NOT TARGET Catch2::Catch2WithMain)
		find_package(Catch2 3 REQUIRED)
	endif ()
	set(TARGET "test_${TEST_NAME}")
	cmake_parse_arguments(PARSE_ARGV 1 "ADD_TEST" "" "" "SOURCES;INCLUDE_DIRS;LIBRARIES")

	list(PREPEND ADD_TEST_SOURCES "tests/${TARGET}.cpp")
	list(TRANSFORM ADD_TEST_SOURCES PREPEND "${CMAKE_SOURCE_DIR}/")

	add_executable("${TARGET}" "${ADD_TEST_SOURCES}")
	target_include_directories("${TARGET}" PRIVATE "${CMAKE_SOURCE_DIR}/src" "${ADD_TEST_INCLUDE_DIRS}")
	target_link_libraries("${TARGET}" PRIVATE Catch2::Catch2WithMain "${ADD_TEST_LIBRARIES}")

	add_test(NAME "${TEST_NAME}" COMMAND "${TARGET}" WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
endfunction ()

# These tests do not require the game data, a display or network access.
add_executable(test_NetworkTiming network/test_timing.cpp)
target_include_directories(test_NetworkTiming PRIVATE "${CMAKE_SOURCE_DIR}/src")
add_test(NAME NetworkTiming COMMAND test_NetworkTiming)

add_executable(test_NetworkTimingLog network/test_timing_log.cpp ../src/C4NetworkTimingLog.cpp)
target_include_directories(test_NetworkTimingLog PRIVATE "${CMAKE_SOURCE_DIR}/src")
target_link_libraries(test_NetworkTimingLog PRIVATE spdlog::spdlog)
add_test(NAME NetworkTimingLog COMMAND test_NetworkTimingLog)

find_package(Python3 3.9 QUIET COMPONENTS Interpreter)
if (Python3_Interpreter_FOUND)
	add_test(NAME NetworkBenchmark COMMAND Python3::Interpreter -B "${CMAKE_CURRENT_SOURCE_DIR}/network/test_netbench.py")
	add_test(NAME NetworkTimingReport COMMAND Python3::Interpreter -B "${CMAKE_CURRENT_SOURCE_DIR}/network/test_timing_report.py")
endif ()
