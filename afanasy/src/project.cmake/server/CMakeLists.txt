file(GLOB_RECURSE src RELATIVE "${CMAKE_CURRENT_SOURCE_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/../../server/*.cpp")
file(GLOB_RECURSE inc RELATIVE "${CMAKE_CURRENT_SOURCE_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/../../server/*.h")

if( PostgreSQL_FOUND )
	include_directories( ${PostgreSQL_INCLUDE_DIRS})
	link_directories( ${PostgreSQL_LIBRARY_DIRS})
else( PostgreSQL_FOUND )
	add_definitions( -DNO_POSTGRESQL )
endif( PostgreSQL_FOUND )

add_executable(afserver ${src} ${inc})
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(af-image-worker ../../image_lab/worker.cpp)
    target_link_libraries(af-image-worker image_store)
    option(IMAGE_LAB_CUDA "Build the optional CUDA driver backend" OFF)
    if(IMAGE_LAB_CUDA)
        find_path(CUDA_DRIVER_INCLUDE cuda.h HINTS /usr/local/cuda/include)
        find_library(CUDA_DRIVER_LIB NAMES cuda libcuda.so.1 HINTS /usr/lib/wsl/lib /usr/local/cuda/lib64/stubs)
        set(IMAGE_LAB_FILTER_PTX "" CACHE FILEPATH "Optional precompiled neighborhood.cu PTX")
        if(IMAGE_LAB_FILTER_PTX)
            set(filter_ptx "${IMAGE_LAB_FILTER_PTX}")
        else()
            find_program(CUDA_NVCC nvcc HINTS /usr/local/cuda/bin REQUIRED)
            set(filter_ptx "${CMAKE_CURRENT_BINARY_DIR}/image-filter.ptx")
            add_custom_command(OUTPUT "${filter_ptx}"
                COMMAND "${CUDA_NVCC}" --ptx "${CMAKE_CURRENT_SOURCE_DIR}/../../image_lab/neighborhood.cu" -o "${filter_ptx}"
                DEPENDS ../../image_lab/neighborhood.cu ../../image_lab/neighborhood.h VERBATIM)
        endif()
        add_custom_target(image_filter_ptx DEPENDS "${filter_ptx}")
        add_dependencies(af-image-worker image_filter_ptx)
        add_custom_target(image_filter_install ALL
            COMMAND ${CMAKE_COMMAND} -E make_directory "${CMAKE_CURRENT_BINARY_DIR}/${OUTPUT_DIRECTORY}"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${filter_ptx}" "${CMAKE_CURRENT_BINARY_DIR}/${OUTPUT_DIRECTORY}/image-filter.ptx"
            DEPENDS image_filter_ptx)
        add_dependencies(af-image-worker image_filter_install)
        target_sources(af-image-worker PRIVATE ../../image_lab/cuda_tile.cpp)
        target_compile_features(af-image-worker PRIVATE cxx_std_17)
        target_compile_definitions(af-image-worker PRIVATE IMAGE_LAB_CUDA)
        target_include_directories(af-image-worker PRIVATE "${CUDA_DRIVER_INCLUDE}")
        target_link_libraries(af-image-worker "${CUDA_DRIVER_LIB}")
    endif()
    target_link_libraries(afserver image_store)
endif()

if( NOT $ENV{AF_ADD_CFLAGS} STREQUAL "" )
   set_target_properties(afserver PROPERTIES COMPILE_FLAGS $ENV{AF_ADD_CFLAGS})
endif( NOT $ENV{AF_ADD_CFLAGS} STREQUAL "" )

if( NOT $ENV{AF_ADD_LFLAGS} STREQUAL "" )
   set_target_properties(afserver PROPERTIES LINK_FLAGS $ENV{AF_ADD_LFLAGS})
endif( NOT $ENV{AF_ADD_LFLAGS} STREQUAL "" )

if(WIN32)
   target_link_libraries(afserver Ws2_32.lib Iphlpapi.lib)
endif(WIN32)

target_link_libraries(afserver afsql $ENV{AF_EXTRA_LIBS} )
