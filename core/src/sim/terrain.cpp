#include "adsb/sim/terrain.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <istream>
#include <limits>

namespace adsb::sim {

std::optional<TerrainGrid> TerrainGrid::read(std::istream& input, std::string& why) {
  auto key = [&] {
    std::string name;
    input >> name;
    for (char& c : name) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return name;
  };
  TerrainGrid grid;
  double x = 0.0, y = 0.0;
  const bool dimensions = key() == "ncols" && (input >> grid.cols_) &&
                          key() == "nrows" && (input >> grid.rows_);
  const std::string x_key = key();
  const bool center = x_key == "xllcenter";
  if (!dimensions || grid.cols_ < 2 || grid.rows_ < 2 || (!center && x_key != "xllcorner") ||
      !(input >> x) || key() != (center ? "yllcenter" : "yllcorner") || !(input >> y) ||
      key() != "cellsize" || !(input >> grid.cell_) || !std::isfinite(grid.cell_) || grid.cell_ <= 0.0) {
    why = "invalid terrain grid header (expected ncols, nrows, lower-left coordinates and cellsize)";
    return std::nullopt;
  }
  grid.west_ = x - (center ? grid.cell_ / 2.0 : 0.0);
  grid.south_ = y - (center ? grid.cell_ / 2.0 : 0.0);
  if (!(grid.west_ >= -180.0 && grid.west_ + grid.cols_ * grid.cell_ <= 180.0 &&
        grid.south_ >= -90.0 && grid.south_ + grid.rows_ * grid.cell_ <= 90.0)) {
    why = "terrain grid must be within WGS-84 latitude and longitude bounds";
    return std::nullopt;
  }
  double nodata = -9999.0;
  input >> std::ws;
  if ((input.peek() == 'n' || input.peek() == 'N') &&
      (key() != "nodata_value" || !(input >> nodata) || !std::isfinite(nodata))) {
    why = "invalid terrain grid NODATA_value";
    return std::nullopt;
  }
  const auto cols = static_cast<std::size_t>(grid.cols_);
  const auto rows = static_cast<std::size_t>(grid.rows_);
  if (rows > grid.elevations_.max_size() / cols) {
    why = "terrain grid dimensions are too large";
    return std::nullopt;
  }
  for (std::size_t i = 0; i < cols * rows; ++i) {
    double z = 0.0;
    if (!(input >> z) || (z != nodata && !(std::abs(z) <= 20'000.0))) {
      why = "terrain grid contains a missing or invalid elevation";
      return std::nullopt;
    }
    grid.elevations_.push_back(z == nodata ? std::numeric_limits<float>::quiet_NaN() : static_cast<float>(z));
  }
  input >> std::ws;
  if (!input.eof()) {
    why = "terrain grid contains extra data after the last row";
    return std::nullopt;
  }
  return grid;
}

std::optional<double> TerrainGrid::elevation_m(double lat, double lon) const {
  const double x = (lon - west_) / cell_;
  const double y = (lat - south_) / cell_;
  if (elevations_.empty() || !(x >= 0.0 && x <= cols_ && y >= 0.0 && y <= rows_)) return std::nullopt;
  // Row zero is at the north end. Extend edge cell centres to the raster
  // boundary so a site in an outer half-cell still has a valid elevation.
  const double col = std::clamp(x - 0.5, 0.0, static_cast<double>(cols_ - 1));
  const double row = std::clamp(rows_ - 0.5 - y, 0.0, static_cast<double>(rows_ - 1));
  const int c = std::min(static_cast<int>(col), cols_ - 2);
  const int r = std::min(static_cast<int>(row), rows_ - 2);
  const double wx[] = {1.0 - (col - c), col - c};
  const double wy[] = {1.0 - (row - r), row - r};
  double elevation = 0.0;
  for (int j = 0; j < 2; ++j) {
    for (int i = 0; i < 2; ++i) {
      const double weight = wx[i] * wy[j];
      if (weight == 0.0) continue;
      const float z = elevations_[static_cast<std::size_t>(r + j) * static_cast<std::size_t>(cols_) +
                                  static_cast<std::size_t>(c + i)];
      if (!std::isfinite(z)) return std::nullopt;
      elevation += weight * static_cast<double>(z);
    }
  }
  return elevation;
}

}  // namespace adsb::sim
