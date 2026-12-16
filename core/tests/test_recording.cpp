#include "adsb/record/recording.hpp"

#include <gtest/gtest.h>

#include <unistd.h>

#include <cstdio>
#include <cstring>
#include <iterator>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

#include "adsb/common/hash.hpp"
#include "adsb/common/rng.hpp"

namespace {

using namespace adsb::record;
namespace fs = std::filesystem;

class TempFile {
 public:
  explicit TempFile(const char* name)
      : path_((fs::temp_directory_path() / (std::string("adsb_test_") + name + "_" +
                                            std::to_string(::getpid()) + ".adsbrec"))
                  .string()) {}
  ~TempFile() { std::error_code ec; fs::remove(path_, ec); }
  const std::string& path() const { return path_; }

 private:
  std::string path_;
};

std::vector<Record> sample_records(int n, std::uint64_t seed = 1) {
  adsb::Rng rng(seed);
  std::vector<Record> v;
  std::uint64_t t = 5'000'000'000;
  for (int i = 0; i < n; ++i) {
    Record r;
    t += rng.below(2'000'000);  // equal timestamps allowed
    r.rx_ns = t;
    r.radio_ts = rng.next() & 0xFFFFFFFFFFFFULL;
    r.line = static_cast<std::uint8_t>(rng.below(2));
    static constexpr std::uint8_t kTypes[] = {'1', '2', '3'};
    r.type = kTypes[rng.below(3)];
    r.len = payload_len_for_type(r.type);
    r.signal = static_cast<std::uint8_t>(rng.next());
    r.flags = static_cast<std::uint8_t>(rng.below(4));  // record_flags bits 0-1
    for (int k = 0; k < r.len; ++k) r.payload[k] = static_cast<std::uint8_t>(rng.next());
    v.push_back(r);
  }
  return v;
}

RecordingInfo sample_info() {
  RecordingInfo info;
  info.has_receiver_position = true;
  info.receiver_lat = 40.0392;
  info.receiver_lon = -88.2781;
  info.receiver_alt_m = 230;
  info.receiver_id = 7;
  info.start_wall_ns = 1'763'337'600'000'000'000ULL;
  info.source = "unit-test";
  return info;
}

void write_all(const std::string& path, const std::vector<Record>& recs) {
  RecordingWriter w;
  std::string err;
  ASSERT_TRUE(w.open(path, sample_info(), &err)) << err;
  for (const auto& r : recs) ASSERT_TRUE(w.append(r));
  ASSERT_TRUE(w.close());
  EXPECT_EQ(w.count(), recs.size());
}

bool same(const Record& a, const Record& b) {
  return a.rx_ns == b.rx_ns && a.radio_ts == b.radio_ts && a.line == b.line && a.type == b.type &&
         a.signal == b.signal && a.len == b.len && a.flags == b.flags &&
         std::memcmp(a.payload, b.payload, a.len) == 0;
}

TEST(Recording, RoundTrip) {
  TempFile tf("roundtrip");
  const auto recs = sample_records(5000);
  write_all(tf.path(), recs);

  RecordingReader rd;
  std::string err;
  ASSERT_TRUE(rd.open(tf.path(), &err)) << err;
  EXPECT_FALSE(rd.truncated());
  EXPECT_EQ(rd.count(), recs.size());
  EXPECT_EQ(rd.duration_ns(), recs.back().rx_ns - recs.front().rx_ns);
  EXPECT_EQ(rd.info().source, "unit-test");
  EXPECT_EQ(rd.info().receiver_id, 7u);
  EXPECT_NEAR(rd.info().receiver_lat, 40.0392, 1e-7);
  EXPECT_NEAR(rd.info().receiver_lon, -88.2781, 1e-7);
  EXPECT_EQ(rd.info().radio_clock_hz, kBeastClockHz);

  Record r;
  std::size_t i = 0;
  while (rd.next(r)) {
    ASSERT_LT(i, recs.size());
    ASSERT_TRUE(same(r, recs[i])) << i;
    ++i;
  }
  EXPECT_EQ(i, recs.size());
  rd.rewind();
  ASSERT_TRUE(rd.next(r));
  EXPECT_TRUE(same(r, recs[0]));
}

// Format version 2 adds a flags byte to each record; version 1 files (20 +
// len bytes per record) are still read, with flags 0.
TEST(Recording, ReadsVersionOneFiles) {
  TempFile v2("v2"), v1("v1");
  auto recs = sample_records(300, 9);
  write_all(v2.path(), recs);
  // Rewrite the version 2 file as version 1: drop each flags byte, fix the
  // CRC (it covers the record bytes).
  std::vector<std::uint8_t> d;
  {
    std::FILE* f = std::fopen(v2.path().c_str(), "rb");
    ASSERT_NE(f, nullptr);
    std::uint8_t buf[4096];
    for (std::size_t n; (n = std::fread(buf, 1, sizeof buf, f)) > 0;) d.insert(d.end(), buf, buf + n);
    std::fclose(f);
  }
  ASSERT_EQ(d[8], 2);
  std::vector<std::uint8_t> out(d.begin(), d.begin() + kHeaderSize);
  out[8] = 1;
  std::uint32_t crc = 0;
  std::size_t pos = kHeaderSize;
  for (std::size_t i = 0; i < recs.size(); ++i) {
    const std::size_t len = d[pos + 19];
    std::vector<std::uint8_t> rec(d.begin() + static_cast<std::ptrdiff_t>(pos), d.begin() + static_cast<std::ptrdiff_t>(pos + 20));
    rec.insert(rec.end(), d.begin() + static_cast<std::ptrdiff_t>(pos + 21), d.begin() + static_cast<std::ptrdiff_t>(pos + 21 + len));
    crc = adsb::crc32(rec.data(), rec.size(), crc);
    out.insert(out.end(), rec.begin(), rec.end());
    pos += 21 + len;
  }
  std::vector<std::uint8_t> footer(d.end() - static_cast<std::ptrdiff_t>(kFooterSize), d.end());
  std::memcpy(footer.data() + 16, &crc, 4);
  out.insert(out.end(), footer.begin(), footer.end());
  {
    std::FILE* f = std::fopen(v1.path().c_str(), "wb");
    ASSERT_NE(f, nullptr);
    std::fwrite(out.data(), 1, out.size(), f);
    std::fclose(f);
  }
  RecordingReader opened;
  std::string err;
  ASSERT_TRUE(opened.open(v1.path(), &err)) << err;
  // Moving the reader keeps the record layout of the file it holds.
  RecordingReader moved(std::move(opened));
  RecordingReader rd;
  rd = std::move(moved);
  EXPECT_EQ(rd.format_version(), 1u);
  EXPECT_EQ(rd.count(), recs.size());
  EXPECT_EQ(rd.duration_ns(), recs.back().rx_ns - recs.front().rx_ns);
  Record r;
  std::size_t i = 0;
  while (rd.next(r)) {
    Record want = recs[i];
    want.flags = 0;
    ASSERT_TRUE(same(r, want)) << i;
    ++i;
  }
  EXPECT_EQ(i, recs.size());
  // The version 2 file keeps every flag.
  RecordingReader rd2;
  ASSERT_TRUE(rd2.open(v2.path(), &err)) << err;
  EXPECT_EQ(rd2.format_version(), 2u);
  std::size_t flagged = 0;
  for (i = 0; rd2.next(r); ++i) {
    ASSERT_TRUE(same(r, recs[i])) << i;
    flagged += r.changed_upstream() ? 1u : 0u;
  }
  EXPECT_GT(flagged, 100u);
  // An unknown flag bit makes a record corrupt, even with a matching CRC;
  // the writer never writes one.
  d[kHeaderSize + 20] = 0x04;
  {
    const std::uint32_t body_crc = adsb::crc32(d.data() + kHeaderSize, d.size() - kHeaderSize - kFooterSize, 0);
    std::memcpy(d.data() + d.size() - kFooterSize + 16, &body_crc, 4);
  }
  {
    std::FILE* f = std::fopen(v2.path().c_str(), "wb");
    ASSERT_NE(f, nullptr);
    std::fwrite(d.data(), 1, d.size(), f);
    std::fclose(f);
  }
  RecordingReader rd3;
  EXPECT_FALSE(rd3.open(v2.path(), &err));
  recs[0].flags = 0xFF;
  write_all(v2.path(), recs);
  ASSERT_TRUE(rd3.open(v2.path(), &err)) << err;
  ASSERT_TRUE(rd3.next(r));
  EXPECT_EQ(r.flags, adsb::record::record_flags::kKnown);
}

TEST(Recording, EmptyRecording) {
  TempFile tf("empty");
  write_all(tf.path(), {});
  RecordingReader rd;
  std::string err;
  ASSERT_TRUE(rd.open(tf.path(), &err)) << err;
  EXPECT_EQ(rd.count(), 0u);
  Record r;
  EXPECT_FALSE(rd.next(r));
}

TEST(Recording, WriterRejectsBadRecords) {
  TempFile tf("reject");
  RecordingWriter w;
  std::string err;
  ASSERT_TRUE(w.open(tf.path(), sample_info(), &err));
  Record r;
  r.type = '3';
  r.len = 7;  // wrong length for a long frame
  EXPECT_FALSE(w.append(r));
  r.len = 14;
  r.rx_ns = 100;
  EXPECT_TRUE(w.append(r));
  r.rx_ns = 99;  // time going backwards
  EXPECT_FALSE(w.append(r));
  r.rx_ns = 100;  // equal is fine
  EXPECT_TRUE(w.append(r));
  EXPECT_TRUE(w.close());
}

std::vector<char> slurp(const std::string& p) {
  std::ifstream f(p, std::ios::binary);
  return {std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>()};
}
void spit(const std::string& p, const std::vector<char>& d) {
  std::ofstream f(p, std::ios::binary | std::ios::trunc);
  f.write(d.data(), static_cast<std::streamsize>(d.size()));
}

TEST(Recording, DetectsCorruption) {
  TempFile tf("corrupt");
  const auto recs = sample_records(200);
  write_all(tf.path(), recs);
  auto bytes = slurp(tf.path());
  bytes[kHeaderSize + 25] = static_cast<char>(bytes[kHeaderSize + 25] ^ 0x01);  // inside record 0's payload
  spit(tf.path(), bytes);
  RecordingReader rd;
  std::string err;
  EXPECT_FALSE(rd.open(tf.path(), &err));
  EXPECT_NE(err.find("CRC"), std::string::npos) << err;
}

TEST(Recording, RecoversTruncatedFile) {
  TempFile tf("truncated");
  const auto recs = sample_records(300);
  write_all(tf.path(), recs);
  auto bytes = slurp(tf.path());
  // Simulate a recorder killed mid-write: drop the footer and half a record.
  bytes.resize(bytes.size() - kFooterSize - 9);
  spit(tf.path(), bytes);

  RecordingReader strict;
  std::string err;
  EXPECT_FALSE(strict.open(tf.path(), &err)) << "a file without a footer must not open silently";

  RecordingReader rd;
  ASSERT_TRUE(rd.open(tf.path(), &err, /*allow_truncated=*/true)) << err;
  EXPECT_TRUE(rd.truncated());
  EXPECT_EQ(rd.count(), recs.size() - 1) << "every complete record is recovered";
  Record r;
  std::size_t i = 0;
  while (rd.next(r)) ASSERT_TRUE(same(r, recs[i++]));
}

TEST(Recording, FailedOpenLeavesReaderEmpty) {
  // Regression: a failed open() after a successful one kept the previous
  // file's bounds, so next() read past the new (smaller) mapping.
  TempFile good("good"), bad("bad");
  write_all(good.path(), sample_records(2000));
  spit(bad.path(), std::vector<char>(64, 0));
  RecordingReader rd;
  std::string err;
  ASSERT_TRUE(rd.open(good.path(), &err)) << err;
  EXPECT_FALSE(rd.open(bad.path(), &err));
  EXPECT_EQ(rd.count(), 0u);
  Record r;
  EXPECT_FALSE(rd.next(r));
  // Same after a corrupt-footer failure.
  ASSERT_TRUE(rd.open(good.path(), &err)) << err;
  auto bytes = slurp(good.path());
  bytes[kHeaderSize + 30] = static_cast<char>(bytes[kHeaderSize + 30] ^ 1);
  spit(bad.path(), bytes);
  EXPECT_FALSE(rd.open(bad.path(), &err));
  EXPECT_FALSE(rd.next(r));
}

TEST(Recording, RejectsNonRecordings) {
  TempFile tf("garbage");
  spit(tf.path(), std::vector<char>(200, 'x'));
  RecordingReader rd;
  std::string err;
  EXPECT_FALSE(rd.open(tf.path(), &err));
  EXPECT_FALSE(rd.open("/nonexistent/path.adsbrec", &err));
}

}  // namespace
