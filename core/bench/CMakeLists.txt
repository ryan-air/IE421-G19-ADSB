add_executable(adsb_bench
  bench_spsc.cpp
  bench_histogram.cpp
  bench_modes.cpp
  bench_state.cpp
  bench_shm.cpp
  bench_demod.cpp
  bench_arbiter.cpp
)
target_link_libraries(adsb_bench PRIVATE adsb::core benchmark::benchmark_main)
adsb_apply_compiler_options(adsb_bench)

add_executable(adsb-position-prior-study position_prior_study.cpp)
target_link_libraries(adsb-position-prior-study PRIVATE adsb::core)
adsb_apply_compiler_options(adsb-position-prior-study)

add_executable(adsb-kalman-repair-study kalman_repair_study.cpp)
target_link_libraries(adsb-kalman-repair-study PRIVATE adsb::core)
adsb_apply_compiler_options(adsb-kalman-repair-study)
