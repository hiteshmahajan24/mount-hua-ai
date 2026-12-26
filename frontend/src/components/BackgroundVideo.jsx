import introVideo from "../assets/ui/mount_hua_winter_intro.mp4";

export default function BackgroundVideo() {

  return (

    <video

      playsInline
      autoPlay
      muted
      loop

      className="
        absolute
        inset-0
        w-full
        h-full
        object-cover
      "
      style={{
        filter:
          "contrast(1.1) saturate(1.1)"
      }}

    >

      <source

        src={introVideo}

        type="video/mp4"

      />

    </video>

  );

}
