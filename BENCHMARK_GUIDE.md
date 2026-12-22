# Benchmark DTS8

Từ thư mục `venv/DTS` chạy mẫu trung bình với ba lượt đo.

```powershell
..\Scripts\python.exe -m tests.benchmark --rows 100000
```

Để chạy benchmark gần 5 GB khi có tài nguyên, dùng tùy chọn cho phép chạy lớn. Lệnh tạo một bộ CSV giả lập, chạy từng lượt độc lập và dọn vùng xử lý của lượt đó sau khi đo cache.

```powershell
..\Scripts\python.exe -m tests.benchmark --rows 400000 --target-size 5GB --allow-large --output reports/benchmark/stage2-5gb
```

Mỗi lần đo gồm một lượt chưa cache và một lần gửi lại cùng tệp. CSV và JSON ghi toàn bộ dòng đo và trung vị theo chế độ. Thời gian tổng bao gồm kiểm tra hash. Thời gian ingestion đo lưu Bronze và nhận diện/đọc tệp để ghi staging. Thời gian từng bước được lấy từ pipeline, còn thời gian tổng, CPU, đỉnh RSS lấy mẫu và cache được đo bên ngoài. CPU chuẩn hóa theo số CPU logic. Tỷ số nén là tổng byte Bronze chia tổng byte Silver. Throughput chỉ áp dụng cho lượt xử lý mới.

`benchmark_environment.json` ghi phần cứng, phiên bản Python và thư viện, seed, cấu hình và các lần đo. [Kết quả benchmark mặc định](reports/benchmark_results.csv)

Mẫu gần 5 GB dùng cột payload văn bản với các giá trị lặp lại để đạt dung lượng mục tiêu. Tỷ số nén đo được phản ánh mẫu đó.

